"""AWS Lambda handler for FurnishFusion order confirmation emails via Amazon SES.

Deploy this single file to AWS Lambda (Python 3.12 runtime) as
`FurnishFusionOrderConfirmation`.
Required Lambda Environment Variable:
- SENDER_EMAIL: Verified email address in Amazon SES (e.g., noreply@example.com)
Optional Lambda Environment Variable:
- SES_REGION: Defaults to AWS_REGION (us-east-1)
"""

import html
import json
import os
import boto3
from botocore.exceptions import ClientError


def lambda_handler(event, context):
    sender_email = os.environ.get("SENDER_EMAIL", "").strip()
    ses_region = os.environ.get("SES_REGION") or os.environ.get("AWS_REGION", "us-east-1")

    if not sender_email:
        return {
            "statusCode": 500,
            "body": json.dumps({"error": "SENDER_EMAIL environment variable is not configured."}),
        }

    order_id = event.get("order_id", "N/A")
    customer_name = event.get("customer_name", "Valued Customer")
    customer_email = event.get("customer_email", "").strip()
    shipping_address = event.get("shipping_address", "Not provided")
    total_amount = event.get("total_amount", "0.00")
    items = event.get("items", [])

    if not customer_email:
        return {
            "statusCode": 400,
            "body": json.dumps({"error": "customer_email is required."}),
        }

    item_lines_text = "\n".join(
        f"  - {item.get('name')} x{item.get('quantity')} = ${item.get('subtotal')}"
        for item in items
    )
    item_rows_html = "".join(
        f"<tr><td style='padding:6px 10px;border-bottom:1px solid #eee;'>{html.escape(str(item.get('name', '')))}</td>"
        f"<td style='padding:6px 10px;border-bottom:1px solid #eee;text-align:center;'>{html.escape(str(item.get('quantity', '')))}</td>"
        f"<td style='padding:6px 10px;border-bottom:1px solid #eee;text-align:right;'>${html.escape(str(item.get('subtotal', '')))}</td></tr>"
        for item in items
    )

    safe_name = html.escape(str(customer_name))
    safe_order = html.escape(str(order_id))
    safe_addr = html.escape(str(shipping_address))
    safe_total = html.escape(str(total_amount))

    subject = f"FurnishFusion Order Confirmation - {order_id}"
    body_text = (
        f"Hello {customer_name},\n\n"
        f"Thank you for shopping with FurnishFusion! Your order has been confirmed.\n\n"
        f"Order ID: {order_id}\n"
        f"Shipping Address: {shipping_address}\n\n"
        f"Items:\n{item_lines_text}\n\n"
        f"Total Paid: ${total_amount}\n\n"
        f"Best regards,\nThe FurnishFusion Team"
    )
    body_html = f"""
    <html>
      <body style="font-family:Arial,sans-serif;color:#2f2620;background:#f7f3ed;padding:24px;">
        <div style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:10px;padding:24px;border:1px solid #e4ddd3;">
          <h2 style="margin-top:0;color:#2e5a44;">FurnishFusion Order Confirmed</h2>
          <p>Hello <strong>{safe_name}</strong>,</p>
          <p>Thank you for your order! Here is your purchase summary:</p>
          <p><strong>Order ID:</strong> {safe_order}<br>
             <strong>Shipping Address:</strong> {safe_addr}</p>
          <table style="width:100%;border-collapse:collapse;margin:16px 0;">
            <thead>
              <tr style="background:#f3ede4;text-align:left;">
                <th style="padding:8px 10px;">Item</th>
                <th style="padding:8px 10px;text-align:center;">Qty</th>
                <th style="padding:8px 10px;text-align:right;">Subtotal</th>
              </tr>
            </thead>
            <tbody>{item_rows_html}</tbody>
          </table>
          <p style="font-size:16px;text-align:right;"><strong>Total: ${safe_total}</strong></p>
          <hr style="border:none;border-top:1px solid #eee;margin:20px 0;">
          <p style="font-size:12px;color:#6f6257;">Sent automatically via AWS Lambda &amp; Amazon SES.</p>
        </div>
      </body>
    </html>
    """

    ses = boto3.client("ses", region_name=ses_region)
    try:
        response = ses.send_email(
            Source=sender_email,
            Destination={"ToAddresses": [customer_email]},
            Message={
                "Subject": {"Data": subject, "Charset": "UTF-8"},
                "Body": {
                    "Text": {"Data": body_text, "Charset": "UTF-8"},
                    "Html": {"Data": body_html, "Charset": "UTF-8"},
                },
            },
        )
        return {
            "statusCode": 200,
            "body": json.dumps(
                {
                    "message": "Confirmation email sent.",
                    "order_id": order_id,
                    "message_id": response.get("MessageId"),
                }
            ),
        }
    except ClientError as exc:
        error_msg = exc.response["Error"].get("Message", str(exc))
        return {
            "statusCode": 500,
            "body": json.dumps({"error": error_msg, "order_id": order_id}),
        }
