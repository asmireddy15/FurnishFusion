"""FurnishFusion - Cloud-Native Furniture Marketplace (Flask + AWS).

Single-file Flask application demonstrating integration with:
- Amazon DynamoDB (Users, Products, Orders)
- Amazon S3 (Private product asset storage with presigned URLs)
- AWS Lambda + Amazon SES (Automated order confirmation emails)
- AWS EC2 / Auto Scaling Group / Application Load Balancer (/health & IMDSv2)
- AWS IAM (Instance Role credentials via Boto3, no hardcoded keys)
"""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import wraps
import json
import logging
import os
import re
import secrets
import sys
import urllib.request
import uuid

import boto3
from boto3.dynamodb.conditions import Attr
from botocore.exceptions import BotoCoreError, ClientError
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

# ---------------------------------------------------------------------------
# Configuration (via environment variables — never hardcode AWS credentials)
# ---------------------------------------------------------------------------
AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
DYNAMODB_USERS_TABLE = os.environ.get("DYNAMODB_USERS_TABLE", "FurnishFusion_Users")
DYNAMODB_PRODUCTS_TABLE = os.environ.get("DYNAMODB_PRODUCTS_TABLE", "FurnishFusion_Products")
DYNAMODB_ORDERS_TABLE = os.environ.get("DYNAMODB_ORDERS_TABLE", "FurnishFusion_Orders")
S3_BUCKET_NAME = os.environ.get("S3_BUCKET_NAME", "")
LAMBDA_FUNCTION_NAME = os.environ.get("LAMBDA_FUNCTION_NAME", "FurnishFusionOrderConfirmation")

ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "svg"}
CATEGORIES = ["Sofas", "Tables", "Chairs", "Beds", "Storage", "Lighting"]

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("furnishfusion")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "furnishfusion-lab-secret-change-me")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,  # 5 MB max upload size
)

# ---------------------------------------------------------------------------
# AWS SDK (Boto3) Clients — uses EC2 IAM Instance Profile / AWS SDK chain
# ---------------------------------------------------------------------------
dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
dynamodb_client = boto3.client("dynamodb", region_name=AWS_REGION)
s3_client = boto3.client("s3", region_name=AWS_REGION)
lambda_client = boto3.client("lambda", region_name=AWS_REGION)


def users_table():
    return dynamodb.Table(DYNAMODB_USERS_TABLE)


def products_table():
    return dynamodb.Table(DYNAMODB_PRODUCTS_TABLE)


def orders_table():
    return dynamodb.Table(DYNAMODB_ORDERS_TABLE)


# ---------------------------------------------------------------------------
# Sample Catalog & Built-in SVG Asset Generator (for S3 seeding)
# ---------------------------------------------------------------------------
SAMPLE_PRODUCTS = [
    {
        "product_id": "ff-sofa-01",
        "name": "Nordic Linen 3-Seater Sofa",
        "category": "Sofas",
        "price": Decimal("899.00"),
        "stock": 12,
        "description": "Breathable oat-linen upholstery with solid kiln-dried oak legs.",
        "image_key": "products/ff-sofa-01.svg",
        "accent": "#8B5E3C",
    },
    {
        "product_id": "ff-table-01",
        "name": "Walnut Harvest Dining Table",
        "category": "Tables",
        "price": Decimal("649.00"),
        "stock": 8,
        "description": "Seats six comfortably with a warm satin walnut finish and tapered legs.",
        "image_key": "products/ff-table-01.svg",
        "accent": "#5C4033",
    },
    {
        "product_id": "ff-chair-01",
        "name": "Velvet Accent Lounge Chair",
        "category": "Chairs",
        "price": Decimal("329.00"),
        "stock": 15,
        "description": "Deep forest-green velvet shell paired with brushed brass steel legs.",
        "image_key": "products/ff-chair-01.svg",
        "accent": "#2E5A44",
    },
    {
        "product_id": "ff-bed-01",
        "name": "Minimalist Ash Platform Bed",
        "category": "Beds",
        "price": Decimal("749.00"),
        "stock": 6,
        "description": "Queen-size low-profile ash wood frame with quiet slatted support.",
        "image_key": "products/ff-bed-01.svg",
        "accent": "#A67B5B",
    },
    {
        "product_id": "ff-storage-01",
        "name": "Mid-Century Oak Credenza",
        "category": "Storage",
        "price": Decimal("529.00"),
        "stock": 9,
        "description": "Sliding fluted doors with adjustable interior shelving for living rooms.",
        "image_key": "products/ff-storage-01.svg",
        "accent": "#7C5836",
    },
    {
        "product_id": "ff-light-01",
        "name": "Brass Arc Floor Lamp",
        "category": "Lighting",
        "price": Decimal("189.00"),
        "stock": 20,
        "description": "Warm diffused linen drum shade anchored by a weighted marble base.",
        "image_key": "products/ff-light-01.svg",
        "accent": "#B8860B",
    },
]


def build_sample_svg(title, category, accent):
    """Create a clean SVG illustration so seeded products have real S3 assets."""
    safe_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    safe_cat = category.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="600" height="400" viewBox="0 0 600 400">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#f7f3ed"/>
      <stop offset="100%" stop-color="#e8dfd3"/>
    </linearGradient>
  </defs>
  <rect width="600" height="400" fill="url(#bg)"/>
  <circle cx="300" cy="175" r="105" fill="{accent}" opacity="0.14"/>
  <rect x="175" y="150" width="250" height="82" rx="14" fill="{accent}"/>
  <rect x="195" y="122" width="210" height="40" rx="10" fill="{accent}" opacity="0.82"/>
  <rect x="200" y="232" width="16" height="36" rx="4" fill="#3b2f2f"/>
  <rect x="384" y="232" width="16" height="36" rx="4" fill="#3b2f2f"/>
  <text x="300" y="318" font-family="Arial, sans-serif" font-size="18" font-weight="bold" fill="#2f2620" text-anchor="middle">{safe_title}</text>
  <text x="300" y="346" font-family="Arial, sans-serif" font-size="13" fill="#6f6257" text-anchor="middle">{safe_cat} · FurnishFusion S3 Asset</text>
</svg>"""


# ---------------------------------------------------------------------------
# Security Helpers (CSRF, Auth, Role Checks, Input Validation)
# ---------------------------------------------------------------------------
def get_csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(32)
    return session["_csrf_token"]


def verify_csrf():
    session_token = session.get("_csrf_token")
    form_token = request.form.get("csrf_token")
    if not session_token or not form_token or not secrets.compare_digest(session_token, form_token):
        abort(403, description="Invalid or missing CSRF token.")


@app.context_processor
def inject_globals():
    cart = session.get("cart", {})
    cart_count = sum(int(qty) for qty in cart.values()) if isinstance(cart, dict) else 0
    return {
        "csrf_token": get_csrf_token,
        "current_user": {
            "email": session.get("user_email"),
            "name": session.get("user_name"),
            "role": session.get("user_role"),
        },
        "cart_count": cart_count,
        "categories": CATEGORIES,
        "ec2_meta": get_ec2_metadata(),
    }


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_email"):
            flash("Please sign in to continue.", "warning")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("user_email"):
            flash("Please sign in as an administrator.", "warning")
            return redirect(url_for("login", next=request.path))
        if session.get("user_role") != "admin":
            abort(403, description="Administrator access required.")
        return view(*args, **kwargs)

    return wrapped


def is_valid_email(email):
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email or ""))


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_IMAGE_EXTENSIONS


def guess_content_type(ext):
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "svg": "image/svg+xml",
    }.get(ext.lower(), "application/octet-stream")


# ---------------------------------------------------------------------------
# AWS Helper Functions (EC2 Metadata, S3 Presigned URLs, DynamoDB & Lambda)
# ---------------------------------------------------------------------------
_cached_ec2_meta = None


def get_ec2_metadata():
    """Fetch EC2 instance ID and AZ via IMDSv2 with fast fallback for local dev."""
    global _cached_ec2_meta
    if _cached_ec2_meta is not None:
        return _cached_ec2_meta

    meta = {"instance_id": "local-dev", "az": AWS_REGION}
    try:
        token_req = urllib.request.Request(
            "http://169.254.169.254/latest/api/token",
            method="PUT",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
        )
        with urllib.request.urlopen(token_req, timeout=0.25) as resp:
            token = resp.read().decode("utf-8")

        def _fetch(path):
            req = urllib.request.Request(
                f"http://169.254.169.254/latest/meta-data/{path}",
                headers={"X-aws-ec2-metadata-token": token},
            )
            with urllib.request.urlopen(req, timeout=0.25) as r:
                return r.read().decode("utf-8")

        meta = {
            "instance_id": _fetch("instance-id"),
            "az": _fetch("placement/availability-zone"),
        }
    except Exception:
        pass

    _cached_ec2_meta = meta
    return meta


def get_presigned_image_url(image_key):
    """Generate a short-lived S3 presigned URL so the S3 bucket stays private."""
    if not S3_BUCKET_NAME or not image_key:
        return ""
    try:
        return s3_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": S3_BUCKET_NAME, "Key": image_key},
            ExpiresIn=3600,
        )
    except (BotoCoreError, ClientError) as exc:
        logger.warning("Failed to sign S3 URL for %s: %s", image_key, exc)
        return ""


def serialize_product(item):
    """Convert DynamoDB product record into a template/JSON-safe dictionary."""
    return {
        "product_id": item.get("product_id", ""),
        "name": item.get("name", ""),
        "category": item.get("category", "General"),
        "price": float(item.get("price", 0)),
        "stock": int(item.get("stock", 0)),
        "description": item.get("description", ""),
        "image_key": item.get("image_key", ""),
        "image_url": get_presigned_image_url(item.get("image_key", "")),
        "created_at": item.get("created_at", ""),
    }


def serialize_order(item):
    """Convert DynamoDB order record into a template/JSON-safe dictionary."""
    items_out = []
    for line in item.get("items", []):
        items_out.append(
            {
                "product_id": line.get("product_id", ""),
                "name": line.get("name", ""),
                "price": float(line.get("price", 0)),
                "quantity": int(line.get("quantity", 0)),
                "subtotal": float(line.get("subtotal", 0)),
            }
        )
    return {
        "order_id": item.get("order_id", ""),
        "user_email": item.get("user_email", ""),
        "customer_name": item.get("customer_name", ""),
        "items": items_out,
        "total_amount": float(item.get("total_amount", 0)),
        "shipping_address": item.get("shipping_address", ""),
        "status": item.get("status", "Confirmed"),
        "email_status": item.get("email_status", "Pending"),
        "created_at": item.get("created_at", ""),
    }


def ensure_dynamodb_tables():
    """Create required DynamoDB tables via Boto3 if they do not exist yet."""
    table_specs = [
        (DYNAMODB_USERS_TABLE, "email"),
        (DYNAMODB_PRODUCTS_TABLE, "product_id"),
        (DYNAMODB_ORDERS_TABLE, "order_id"),
    ]
    for table_name, pk in table_specs:
        try:
            dynamodb_client.describe_table(TableName=table_name)
            logger.info("DynamoDB table already exists: %s", table_name)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            logger.info("Creating DynamoDB table: %s (PK: %s)", table_name, pk)
            dynamodb_client.create_table(
                TableName=table_name,
                KeySchema=[{"AttributeName": pk, "KeyType": "HASH"}],
                AttributeDefinitions=[{"AttributeName": pk, "AttributeType": "S"}],
                BillingMode="PAY_PER_REQUEST",
            )
            waiter = dynamodb_client.get_waiter("table_exists")
            waiter.wait(TableName=table_name)
            logger.info("DynamoDB table active: %s", table_name)


def seed_sample_catalog():
    """Seed synthetic furniture records into DynamoDB and SVG assets into S3."""
    now = datetime.now(timezone.utc).isoformat()
    created_count = 0
    for prod in SAMPLE_PRODUCTS:
        if S3_BUCKET_NAME:
            svg_body = build_sample_svg(prod["name"], prod["category"], prod["accent"]).encode("utf-8")
            s3_client.put_object(
                Bucket=S3_BUCKET_NAME,
                Key=prod["image_key"],
                Body=svg_body,
                ContentType="image/svg+xml",
            )
        try:
            products_table().put_item(
                Item={
                    "product_id": prod["product_id"],
                    "name": prod["name"],
                    "category": prod["category"],
                    "price": prod["price"],
                    "stock": prod["stock"],
                    "description": prod["description"],
                    "image_key": prod["image_key"],
                    "created_at": now,
                },
                ConditionExpression="attribute_not_exists(product_id)",
            )
            created_count += 1
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
    return created_count


def seed_admin_from_env():
    """Optionally create a synthetic admin user if ADMIN_SEED_EMAIL/PASSWORD are set."""
    email = os.environ.get("ADMIN_SEED_EMAIL", "").strip().lower()
    password = os.environ.get("ADMIN_SEED_PASSWORD", "")
    if not email or not password:
        return False
    try:
        users_table().put_item(
            Item={
                "email": email,
                "full_name": "FurnishFusion Admin",
                "password_hash": generate_password_hash(password),
                "role": "admin",
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            ConditionExpression="attribute_not_exists(email)",
        )
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def invoke_order_confirmation_lambda(order_payload):
    """Invoke AWS Lambda to send the Amazon SES order confirmation email."""
    if not LAMBDA_FUNCTION_NAME:
        return "Skipped (LAMBDA_FUNCTION_NAME not set)"
    try:
        response = lambda_client.invoke(
            FunctionName=LAMBDA_FUNCTION_NAME,
            InvocationType="RequestResponse",
            Payload=json.dumps(order_payload).encode("utf-8"),
        )
        raw_payload = response["Payload"].read().decode("utf-8")
        result = json.loads(raw_payload) if raw_payload else {}
        if response.get("FunctionError"):
            return f"Lambda error: {result.get('errorMessage', 'Execution failed')}"
        if result.get("statusCode") == 200:
            body = json.loads(result.get("body", "{}")) if isinstance(result.get("body"), str) else result
            msg_id = body.get("message_id", "sent")
            return f"Sent via Lambda + SES ({msg_id})"
        return f"SES warning: {result.get('body', 'Check Lambda/SES logs')}"
    except (BotoCoreError, ClientError, ValueError) as exc:
        logger.warning("Lambda invocation failed: %s", exc)
        return f"Delivery error: {exc}"


# ---------------------------------------------------------------------------
# Web Routes (HTML Pages & Forms)
# ---------------------------------------------------------------------------
@app.route("/health")
def health():
    """Health check endpoint for the AWS Application Load Balancer Target Group."""
    return jsonify(
        {
            "status": "healthy",
            "service": "furnishfusion",
            "instance_id": get_ec2_metadata()["instance_id"],
        }
    ), 200


@app.route("/")
def index():
    """Catalog browsing page with category, search, and max-price filters."""
    search = request.args.get("q", "").strip().lower()
    category = request.args.get("category", "All").strip()
    max_price_raw = request.args.get("max_price", "").strip()

    max_price = None
    if max_price_raw:
        try:
            max_price = float(max_price_raw)
        except ValueError:
            flash("Max price must be a valid number.", "warning")

    products = []
    aws_error = None
    try:
        resp = products_table().scan()
        items = resp.get("Items", [])
        for raw in items:
            prod = serialize_product(raw)
            if category and category != "All" and prod["category"] != category:
                continue
            if search and search not in prod["name"].lower() and search not in prod["description"].lower():
                continue
            if max_price is not None and prod["price"] > max_price:
                continue
            products.append(prod)
        products.sort(key=lambda p: p["name"])
    except (BotoCoreError, ClientError) as exc:
        aws_error = f"Unable to load catalog from DynamoDB ({exc})."
        logger.error(aws_error)

    return render_template(
        "index.html",
        products=products,
        selected_category=category,
        search_query=request.args.get("q", ""),
        max_price=max_price_raw,
        aws_error=aws_error,
        s3_configured=bool(S3_BUCKET_NAME),
    )


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        verify_csrf()
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if len(full_name) < 2:
            flash("Please enter your full name (at least 2 characters).", "danger")
            return render_template("register.html")
        if not is_valid_email(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("register.html")
        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "danger")
            return render_template("register.html")

        try:
            users_table().put_item(
                Item={
                    "email": email,
                    "full_name": full_name,
                    "password_hash": generate_password_hash(password),
                    "role": "customer",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
                ConditionExpression="attribute_not_exists(email)",
            )
            flash("Account created! Please sign in.", "success")
            return redirect(url_for("login"))
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                flash("An account with this email already exists.", "danger")
            else:
                flash(f"Registration error: {exc}", "danger")
        except BotoCoreError as exc:
            flash(f"AWS connection error: {exc}", "danger")

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        verify_csrf()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not is_valid_email(email) or not password:
            flash("Email and password are required.", "danger")
            return render_template("login.html")

        try:
            resp = users_table().get_item(Key={"email": email})
            user = resp.get("Item")
            if not user or not check_password_hash(user["password_hash"], password):
                flash("Invalid email or password.", "danger")
                return render_template("login.html")

            session["user_email"] = user["email"]
            session["user_name"] = user.get("full_name", user["email"])
            session["user_role"] = user.get("role", "customer")
            flash(f"Welcome back, {session['user_name']}!", "success")
            next_url = request.args.get("next") or url_for("index")
            if not next_url.startswith("/"):
                next_url = url_for("index")
            return redirect(next_url)
        except (BotoCoreError, ClientError) as exc:
            flash(f"Unable to sign in via DynamoDB: {exc}", "danger")

    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    verify_csrf()
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("index"))


@app.route("/cart")
def view_cart():
    cart = session.get("cart", {})
    cart_items = []
    total = 0.0

    if cart:
        try:
            for product_id, qty in list(cart.items()):
                resp = products_table().get_item(Key={"product_id": product_id})
                item = resp.get("Item")
                if not item:
                    continue
                prod = serialize_product(item)
                quantity = max(1, int(qty))
                subtotal = round(prod["price"] * quantity, 2)
                total += subtotal
                cart_items.append(
                    {
                        "product": prod,
                        "quantity": quantity,
                        "subtotal": subtotal,
                    }
                )
        except (BotoCoreError, ClientError) as exc:
            flash(f"Could not load cart items from DynamoDB: {exc}", "danger")

    return render_template("cart.html", cart_items=cart_items, total=round(total, 2))


@app.route("/cart/add", methods=["POST"])
def add_to_cart():
    verify_csrf()
    product_id = request.form.get("product_id", "").strip()
    try:
        qty = int(request.form.get("quantity", "1"))
    except ValueError:
        qty = 0

    if not product_id or qty < 1 or qty > 20:
        flash("Quantity must be between 1 and 20.", "warning")
        return redirect(url_for("index"))

    try:
        resp = products_table().get_item(Key={"product_id": product_id})
        item = resp.get("Item")
        if not item:
            flash("Product not found.", "danger")
            return redirect(url_for("index"))
        stock = int(item.get("stock", 0))
        cart = dict(session.get("cart", {}))
        new_qty = int(cart.get(product_id, 0)) + qty
        if new_qty > stock:
            flash(f"Only {stock} unit(s) of {item['name']} are currently in stock.", "warning")
            return redirect(url_for("index"))
        cart[product_id] = new_qty
        session["cart"] = cart
        flash(f"Added {qty} x {item['name']} to your cart.", "success")
    except (BotoCoreError, ClientError) as exc:
        flash(f"DynamoDB error while updating cart: {exc}", "danger")

    return redirect(url_for("index"))


@app.route("/cart/update", methods=["POST"])
def update_cart():
    verify_csrf()
    product_id = request.form.get("product_id", "").strip()
    action = request.form.get("action", "update")
    cart = dict(session.get("cart", {}))

    if action == "remove":
        cart.pop(product_id, None)
        session["cart"] = cart
        flash("Item removed from cart.", "info")
        return redirect(url_for("view_cart"))

    try:
        qty = int(request.form.get("quantity", "1"))
    except ValueError:
        qty = 0

    if qty <= 0:
        cart.pop(product_id, None)
        session["cart"] = cart
        flash("Item removed from cart.", "info")
        return redirect(url_for("view_cart"))

    try:
        resp = products_table().get_item(Key={"product_id": product_id})
        item = resp.get("Item")
        if not item:
            cart.pop(product_id, None)
            session["cart"] = cart
            flash("Product no longer exists.", "warning")
            return redirect(url_for("view_cart"))
        stock = int(item.get("stock", 0))
        if qty > stock:
            flash(f"Only {stock} unit(s) available for {item['name']}.", "warning")
            return redirect(url_for("view_cart"))
        cart[product_id] = qty
        session["cart"] = cart
        flash("Cart quantity updated.", "success")
    except (BotoCoreError, ClientError) as exc:
        flash(f"Unable to verify stock in DynamoDB: {exc}", "danger")

    return redirect(url_for("view_cart"))


@app.route("/checkout", methods=["POST"])
@login_required
def checkout():
    verify_csrf()
    cart = dict(session.get("cart", {}))
    shipping_address = request.form.get("shipping_address", "").strip()

    if not cart:
        flash("Your cart is empty.", "warning")
        return redirect(url_for("view_cart"))
    if len(shipping_address) < 8:
        flash("Please provide a complete shipping address (at least 8 characters).", "danger")
        return redirect(url_for("view_cart"))

    order_items = []
    decremented = []
    total_amount = Decimal("0.00")

    try:
        # Atomically reserve inventory in DynamoDB to prevent overselling
        for product_id, qty_raw in cart.items():
            qty = int(qty_raw)
            if qty <= 0:
                continue
            resp = products_table().update_item(
                Key={"product_id": product_id},
                UpdateExpression="SET stock = stock - :q",
                ConditionExpression="attribute_exists(product_id) AND stock >= :q",
                ExpressionAttributeValues={":q": qty},
                ReturnValues="ALL_NEW",
            )
            updated = resp["Attributes"]
            unit_price = Decimal(str(updated["price"]))
            line_subtotal = (unit_price * qty).quantize(Decimal("0.01"))
            total_amount += line_subtotal
            decremented.append((product_id, qty))
            order_items.append(
                {
                    "product_id": product_id,
                    "name": updated["name"],
                    "price": unit_price,
                    "quantity": qty,
                    "subtotal": line_subtotal,
                }
            )

        if not order_items:
            flash("No valid items in cart.", "warning")
            return redirect(url_for("view_cart"))

        order_id = f"FF-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        created_at = datetime.now(timezone.utc).isoformat()

        # Trigger AWS Lambda -> Amazon SES confirmation email
        lambda_payload = {
            "order_id": order_id,
            "customer_name": session["user_name"],
            "customer_email": session["user_email"],
            "shipping_address": shipping_address,
            "total_amount": f"{total_amount:.2f}",
            "items": [
                {
                    "name": line["name"],
                    "quantity": line["quantity"],
                    "subtotal": f"{line['subtotal']:.2f}",
                }
                for line in order_items
            ],
        }
        email_status = invoke_order_confirmation_lambda(lambda_payload)

        orders_table().put_item(
            Item={
                "order_id": order_id,
                "user_email": session["user_email"],
                "customer_name": session["user_name"],
                "items": order_items,
                "total_amount": total_amount,
                "shipping_address": shipping_address,
                "status": "Confirmed",
                "email_status": email_status,
                "created_at": created_at,
            }
        )

        session["cart"] = {}
        flash(f"Order {order_id} placed! Confirmation status: {email_status}", "success")
        return redirect(url_for("orders", highlight=order_id))

    except ClientError as exc:
        # Roll back any stock already decremented in this checkout attempt
        for pid, qty in decremented:
            try:
                products_table().update_item(
                    Key={"product_id": pid},
                    UpdateExpression="SET stock = stock + :q",
                    ExpressionAttributeValues={":q": qty},
                )
            except Exception:
                pass
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            flash("One or more items ran out of stock during checkout. Please review your cart.", "danger")
        else:
            flash(f"Checkout failed: {exc}", "danger")
        return redirect(url_for("view_cart"))
    except BotoCoreError as exc:
        flash(f"AWS service error during checkout: {exc}", "danger")
        return redirect(url_for("view_cart"))


@app.route("/orders")
@login_required
def orders():
    highlight = request.args.get("highlight", "")
    is_admin = session.get("user_role") == "admin"
    user_orders = []
    try:
        if is_admin:
            resp = orders_table().scan()
        else:
            resp = orders_table().scan(FilterExpression=Attr("user_email").eq(session["user_email"]))
        user_orders = [serialize_order(o) for o in resp.get("Items", [])]
        user_orders.sort(key=lambda o: o["created_at"], reverse=True)
    except (BotoCoreError, ClientError) as exc:
        flash(f"Unable to load orders from DynamoDB: {exc}", "danger")

    return render_template("orders.html", orders=user_orders, highlight=highlight, is_admin=is_admin)


# ---------------------------------------------------------------------------
# Admin Routes (Inventory + S3 Asset Management)
# ---------------------------------------------------------------------------
@app.route("/admin")
@admin_required
def admin_dashboard():
    products = []
    try:
        resp = products_table().scan()
        products = [serialize_product(p) for p in resp.get("Items", [])]
        products.sort(key=lambda p: p["name"])
    except (BotoCoreError, ClientError) as exc:
        flash(f"Unable to load inventory: {exc}", "danger")

    return render_template(
        "admin.html",
        products=products,
        s3_bucket=S3_BUCKET_NAME or "(Not configured)",
        lambda_name=LAMBDA_FUNCTION_NAME or "(Not configured)",
        aws_region=AWS_REGION,
        tables={
            "users": DYNAMODB_USERS_TABLE,
            "products": DYNAMODB_PRODUCTS_TABLE,
            "orders": DYNAMODB_ORDERS_TABLE,
        },
    )


@app.route("/admin/products/add", methods=["POST"])
@admin_required
def admin_add_product():
    verify_csrf()
    name = request.form.get("name", "").strip()
    category = request.form.get("category", "Sofas").strip()
    description = request.form.get("description", "").strip()
    price_raw = request.form.get("price", "").strip()
    stock_raw = request.form.get("stock", "").strip()
    image_file = request.files.get("image")

    if len(name) < 2 or category not in CATEGORIES or len(description) < 5:
        flash("Please provide valid product name, category, and description.", "danger")
        return redirect(url_for("admin_dashboard"))

    try:
        price = Decimal(price_raw).quantize(Decimal("0.01"))
        stock = int(stock_raw)
        if price <= 0 or stock < 0:
            raise ValueError("Invalid range")
    except (InvalidOperation, ValueError):
        flash("Price must be > 0 and stock must be >= 0.", "danger")
        return redirect(url_for("admin_dashboard"))

    product_id = f"ff-{uuid.uuid4().hex[:8]}"
    image_key = f"products/{product_id}.svg"

    try:
        if not S3_BUCKET_NAME:
            flash("S3_BUCKET_NAME environment variable is required to store product assets.", "danger")
            return redirect(url_for("admin_dashboard"))

        if image_file and image_file.filename:
            filename = secure_filename(image_file.filename)
            if not allowed_file(filename):
                flash("Allowed image types: png, jpg, jpeg, webp, svg.", "danger")
                return redirect(url_for("admin_dashboard"))
            ext = filename.rsplit(".", 1)[1].lower()
            image_key = f"products/{product_id}.{ext}"
            s3_client.put_object(
                Bucket=S3_BUCKET_NAME,
                Key=image_key,
                Body=image_file.read(),
                ContentType=guess_content_type(ext),
            )
        else:
            svg_bytes = build_sample_svg(name, category, "#6B4F3A").encode("utf-8")
            s3_client.put_object(
                Bucket=S3_BUCKET_NAME,
                Key=image_key,
                Body=svg_bytes,
                ContentType="image/svg+xml",
            )

        products_table().put_item(
            Item={
                "product_id": product_id,
                "name": name,
                "category": category,
                "price": price,
                "stock": stock,
                "description": description,
                "image_key": image_key,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            ConditionExpression="attribute_not_exists(product_id)",
        )
        flash(f"Product '{name}' created and asset uploaded to S3 ({image_key}).", "success")
    except (BotoCoreError, ClientError) as exc:
        flash(f"AWS error while adding product: {exc}", "danger")

    return redirect(url_for("admin_dashboard"))


@app.route("/admin/products/<product_id>/stock", methods=["POST"])
@admin_required
def admin_update_stock(product_id):
    verify_csrf()
    try:
        new_stock = int(request.form.get("stock", "0"))
        if new_stock < 0:
            raise ValueError
    except ValueError:
        flash("Stock must be a non-negative integer.", "danger")
        return redirect(url_for("admin_dashboard"))

    try:
        products_table().update_item(
            Key={"product_id": product_id},
            UpdateExpression="SET stock = :s",
            ConditionExpression="attribute_exists(product_id)",
            ExpressionAttributeValues={":s": new_stock},
        )
        flash(f"Updated stock for {product_id} to {new_stock}.", "success")
    except (BotoCoreError, ClientError) as exc:
        flash(f"Could not update stock: {exc}", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/products/<product_id>/delete", methods=["POST"])
@admin_required
def admin_delete_product(product_id):
    verify_csrf()
    try:
        resp = products_table().delete_item(
            Key={"product_id": product_id},
            ReturnValues="ALL_OLD",
        )
        deleted = resp.get("Attributes")
        if deleted and S3_BUCKET_NAME and deleted.get("image_key"):
            s3_client.delete_object(Bucket=S3_BUCKET_NAME, Key=deleted["image_key"])
        flash(f"Deleted product {product_id} and its S3 asset.", "info")
    except (BotoCoreError, ClientError) as exc:
        flash(f"Error deleting product: {exc}", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/seed", methods=["POST"])
@admin_required
def admin_seed_catalog():
    verify_csrf()
    try:
        created = seed_sample_catalog()
        flash(f"Catalog synced! Added {created} sample furniture item(s) and S3 assets.", "success")
    except (BotoCoreError, ClientError) as exc:
        flash(f"Seeding error: {exc}", "danger")
    return redirect(url_for("admin_dashboard"))


# ---------------------------------------------------------------------------
# RESTful JSON API Endpoints (Objective 3)
# ---------------------------------------------------------------------------
@app.route("/api/products", methods=["GET"])
def api_list_products():
    category = request.args.get("category")
    try:
        resp = products_table().scan()
        items = [serialize_product(p) for p in resp.get("Items", [])]
        if category and category != "All":
            items = [p for p in items if p["category"] == category]
        return jsonify({"count": len(items), "products": items}), 200
    except (BotoCoreError, ClientError) as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/products/<product_id>", methods=["GET"])
def api_get_product(product_id):
    try:
        resp = products_table().get_item(Key={"product_id": product_id})
        item = resp.get("Item")
        if not item:
            return jsonify({"error": "Product not found"}), 404
        return jsonify(serialize_product(item)), 200
    except (BotoCoreError, ClientError) as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/orders", methods=["GET"])
def api_list_orders():
    if not session.get("user_email"):
        return jsonify({"error": "Authentication required"}), 401
    try:
        if session.get("user_role") == "admin":
            resp = orders_table().scan()
        else:
            resp = orders_table().scan(FilterExpression=Attr("user_email").eq(session["user_email"]))
        items = [serialize_order(o) for o in resp.get("Items", [])]
        return jsonify({"count": len(items), "orders": items}), 200
    except (BotoCoreError, ClientError) as exc:
        return jsonify({"error": str(exc)}), 500


# ---------------------------------------------------------------------------
# CLI Entrypoint (python app.py init  OR  local test run)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "init":
        print("Ensuring DynamoDB tables exist...")
        ensure_dynamodb_tables()
        print("Seeding sample furniture catalog and S3 assets...")
        added = seed_sample_catalog()
        admin_created = seed_admin_from_env()
        print(f"Done. Sample products added: {added}. Admin seeded: {admin_created}.")
    else:
        port = int(os.environ.get("PORT", "8000"))
        app.run(host="0.0.0.0", port=port, debug=False)
