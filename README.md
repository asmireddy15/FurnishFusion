# FurnishFusion — Cloud-Native Furniture Marketplace

FurnishFusion is a beginner-friendly Flask e-commerce application built on AWS. It demonstrates scalable EC2 hosting behind an Application Load Balancer and Auto Scaling Group, NoSQL persistence with Amazon DynamoDB, private media storage with Amazon S3 presigned URLs, automated email confirmations via AWS Lambda and Amazon SES, and least-privilege access control with AWS IAM.

## Repository Structure

```text
FurnishFusion/
├── templates/
│   ├── base.html
│   ├── index.html
│   ├── login.html
│   ├── register.html
│   ├── cart.html
│   ├── orders.html
│   └── admin.html
├── app.py
├── lambda_function.py
├── requirements.txt
├── README.md
└── .gitignore
```

> **Why `lambda_function.py` is separate:** AWS Lambda runs as a serverless function outside the EC2 Flask server. Deploy `lambda_function.py` to AWS Lambda (`FurnishFusionOrderConfirmation`) while `app.py` runs on EC2 and invokes it via Boto3.

## AWS Services & Resource Names

| Service | Resource Name | Purpose |
| :--- | :--- | :--- |
| **Amazon DynamoDB** | `FurnishFusion_Users` (PK: `email`) | User accounts, hashed passwords, roles |
| **Amazon DynamoDB** | `FurnishFusion_Products` (PK: `product_id`) | Furniture catalog, pricing, atomic stock |
| **Amazon DynamoDB** | `FurnishFusion_Orders` (PK: `order_id`) | Order history and SES delivery status |
| **Amazon S3** | `furnishfusion-assets-<unique-id>` | Private product images (presigned URLs) |
| **AWS Lambda** | `FurnishFusionOrderConfirmation` | Serverless handler sending SES emails |
| **Amazon SES** | Verified test email identity | Delivers order confirmation emails |
| **EC2 + ALB + ASG** | `FurnishFusion-ALB`, `FurnishFusion-ASG` | Auto-scaled Flask hosting on port `8000` |
| **AWS IAM** | `FurnishFusion-EC2-Role`, `FurnishFusion-Lambda-Role` | Credential-free Boto3 access |

## Quick Setup on EC2 (Amazon Linux 2023)

1. Install Git and Python 3:
   ```bash
   sudo dnf update -y
   sudo dnf install -y git python3 python3-pip
   ```

2. Clone your GitHub repository and install dependencies:
   ```bash
   git clone https://github.com/<your-username>/FurnishFusion.git
   cd FurnishFusion
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. Configure environment variables (never commit secrets to GitHub):
   ```bash
   export AWS_REGION="us-east-1"
   export FLASK_SECRET_KEY="replace-with-a-long-random-string"
   export DYNAMODB_USERS_TABLE="FurnishFusion_Users"
   export DYNAMODB_PRODUCTS_TABLE="FurnishFusion_Products"
   export DYNAMODB_ORDERS_TABLE="FurnishFusion_Orders"
   export S3_BUCKET_NAME="furnishfusion-assets-<your-unique-id>"
   export LAMBDA_FUNCTION_NAME="FurnishFusionOrderConfirmation"
   ```

4. Initialize DynamoDB tables (if not created manually) and seed 6 sample furniture items + S3 assets:
   ```bash
   python app.py init
   ```

5. Start the application with Gunicorn on port `8000`:
   ```bash
   gunicorn --bind 0.0.0.0:8000 app:app
   ```
   Open `http://<EC2-Public-IP>:8000` or `http://<ALB-DNS-Name>` in your browser. Press `Ctrl+C` to stop the foreground server.

## SES Sandbox & Security Notes
- New AWS accounts start in **Amazon SES Sandbox mode**, meaning both `SENDER_EMAIL` (configured in Lambda) and the customer test email used at checkout must be verified in the SES Console.
- This lab uses synthetic sample data over HTTP on port `8000` (or ALB port `80`). Production deployments must use HTTPS with an ACM certificate on the Load Balancer.
