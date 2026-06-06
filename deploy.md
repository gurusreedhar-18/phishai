# AI-PhishGuard Deployment Guide

## Architecture Overview

- **Frontend**: Static HTML/CSS/JS hosted on S3 + CloudFront
- **Backend**: API Gateway + Lambda (Python) + DynamoDB
- **Auth**: Company auth form (email + OTP via n8n webhook, no Cognito)
- **ML Model**: Packaged inside Lambda layer
- **Secret**: `arn:aws:secretsmanager:us-east-1:976193236457:secret:opencrm/frappe-api-key-iQgSaZ`

---

## Prerequisites

- AWS CLI configured with appropriate permissions
- Python 3.11+
- Node.js (for frontend build if needed)
- S3, Lambda, API Gateway, DynamoDB, CloudFront, Secrets Manager access

---

## Backend Deployment (Serverless)

### 1. Create DynamoDB Tables

```bash
# Users table
aws dynamodb create-table \
  --table-name phishguard-users \
  --attribute-definitions AttributeName=email,AttributeType=S \
  --key-schema AttributeName=email,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST

# URL History table
aws dynamodb create-table \
  --table-name phishguard-url-history \
  --attribute-definitions \
    AttributeName=user_email,AttributeType=S \
    AttributeName=created_at,AttributeType=S \
  --key-schema \
    AttributeName=user_email,KeyType=HASH \
    AttributeName=created_at,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST
```

### 2. Create Lambda Layer (ML Model + Dependencies)

```bash
mkdir -p lambda-layer/python
pip install scikit-learn numpy scipy -t lambda-layer/python/
cp model.pkl lambda-layer/python/
cp feature_extraction.py lambda-layer/python/

cd lambda-layer
zip -r ../phishguard-layer.zip .
cd ..

aws lambda publish-layer-version \
  --layer-name phishguard-ml-layer \
  --zip-file fileb://phishguard-layer.zip \
  --compatible-runtimes python3.11
```

### 3. Create Lambda IAM Role

```bash
aws iam create-role \
  --role-name phishguard-lambda-role \
  --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{
      "Effect": "Allow",
      "Principal": {"Service": "lambda.amazonaws.com"},
      "Action": "sts:AssumeRole"
    }]
  }'

aws iam put-role-policy \
  --role-name phishguard-lambda-role \
  --policy-name phishguard-policy \
  --policy-document '{
    "Version": "2012-10-17",
    "Statement": [
      {
        "Effect": "Allow",
        "Action": ["dynamodb:*"],
        "Resource": "arn:aws:dynamodb:us-east-1:976193236457:table/phishguard-*"
      },
      {
        "Effect": "Allow",
        "Action": ["secretsmanager:GetSecretValue"],
        "Resource": "arn:aws:secretsmanager:us-east-1:976193236457:secret:opencrm/frappe-api-key-iQgSaZ"
      },
      {
        "Effect": "Allow",
        "Action": ["logs:*"],
        "Resource": "*"
      }
    ]
  }'
```

### 4. Deploy Lambda Functions

Create `lambda/register.py`:

```python
import json, boto3, uuid, functools, secrets, string
from datetime import datetime

dynamodb = boto3.resource('dynamodb')
users_table = dynamodb.Table('phishguard-users')

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Headers': 'Content-Type,Authorization',
    'Access-Control-Allow-Methods': 'OPTIONS,POST'
}

@functools.lru_cache(maxsize=1)
def get_frappe_api_token():
    client = boto3.client('secretsmanager', region_name='us-east-1')
    response = client.get_secret_value(
        SecretId='arn:aws:secretsmanager:us-east-1:976193236457:secret:opencrm/frappe-api-key-iQgSaZ'
    )
    secret = response['SecretString'].strip()
    return secret if secret.startswith('token ') else f'token {secret}'

def lambda_handler(event, context):
    try:
        body = json.loads(event['body'])
        email = body['email']
        name = body['name']
        mobile = body.get('mobile', '')

        import random
        otp = str(random.randint(100000, 999999))

        # Trigger n8n webhook for OTP email
        try:
            import urllib3
            http = urllib3.PoolManager()
            http.request('POST',
                'https://n8n.digitransolutions.in/webhook/digitranva-lead-intake',
                headers={'Content-Type': 'application/json', 'Authorization': get_frappe_api_token()},
                body=json.dumps({
                    'first_name': name.split()[0],
                    'last_name': ' '.join(name.split()[1:]),
                    'email': email, 'mobile': mobile,
                    'organization': 'PhishGuard', 'action': 'create_lead',
                    'otp': otp, 'send_otp': True
                })
            )
        except Exception as e:
            print(f"n8n webhook failed: {e}")

        # Upsert user
        response = users_table.get_item(Key={'email': email})
        if 'Item' in response:
            users_table.update_item(
                Key={'email': email},
                UpdateExpression='SET otp = :otp, #n = :name',
                ExpressionAttributeValues={':otp': otp, ':name': name},
                ExpressionAttributeNames={'#n': 'name'}
            )
        else:
            users_table.put_item(Item={
                'email': email, 'name': name, 'mobile': mobile,
                'otp': otp, 'api_key': str(uuid.uuid4()),
                'requests_made': 0, 'created_at': datetime.utcnow().isoformat()
            })

        return {'statusCode': 200, 'headers': CORS_HEADERS,
                'body': json.dumps({'requiresOTP': True, 'message': 'OTP sent to email'})}
    except Exception as e:
        return {'statusCode': 500, 'headers': CORS_HEADERS, 'body': json.dumps({'error': str(e)})}
```

Create `lambda/verify_otp.py`:

```python
import json, boto3, secrets

dynamodb = boto3.resource('dynamodb')
users_table = dynamodb.Table('phishguard-users')

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Headers': 'Content-Type,Authorization',
    'Access-Control-Allow-Methods': 'OPTIONS,POST'
}

def lambda_handler(event, context):
    try:
        body = json.loads(event['body'])
        email = body['email']
        otp = body['otp']

        response = users_table.get_item(Key={'email': email})
        if 'Item' not in response:
            return {'statusCode': 404, 'headers': CORS_HEADERS, 'body': json.dumps({'error': 'User not found'})}

        user = response['Item']
        if user.get('otp') != otp:
            return {'statusCode': 401, 'headers': CORS_HEADERS, 'body': json.dumps({'error': 'Invalid OTP'})}

        # Generate session token
        session_token = secrets.token_hex(32)
        users_table.update_item(
            Key={'email': email},
            UpdateExpression='SET session_token = :t, otp = :empty',
            ExpressionAttributeValues={':t': session_token, ':empty': ''}
        )

        return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': json.dumps({
            'token': session_token,
            'user': {'email': email, 'name': user.get('name'), 'api_key': user.get('api_key'),
                     'requests_made': int(user.get('requests_made', 0))}
        })}
    except Exception as e:
        return {'statusCode': 500, 'headers': CORS_HEADERS, 'body': json.dumps({'error': str(e)})}
```

Create `lambda/predict.py`:

```python
import json, boto3, pickle, os, sys
sys.path.insert(0, '/opt/python')
from feature_extraction import extract_features

dynamodb = boto3.resource('dynamodb')
users_table = dynamodb.Table('phishguard-users')
history_table = dynamodb.Table('phishguard-url-history')

model = pickle.load(open('/opt/python/model.pkl', 'rb'))

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Headers': 'Content-Type,Authorization',
    'Access-Control-Allow-Methods': 'OPTIONS,POST'
}

def lambda_handler(event, context):
    try:
        body = json.loads(event['body'])
        token = event.get('headers', {}).get('authorization', '')
        url = body['url']

        # Auth via session token
        from boto3.dynamodb.conditions import Attr
        response = users_table.scan(FilterExpression=Attr('session_token').eq(token))
        items = response.get('Items', [])
        if not items:
            return {'statusCode': 401, 'headers': CORS_HEADERS, 'body': json.dumps({'error': 'Unauthorized'})}

        user = items[0]
        if int(user.get('requests_made', 0)) >= 100:
            return {'statusCode': 429, 'headers': CORS_HEADERS, 'body': json.dumps({'error': 'Limit reached'})}

        features = extract_features(url)
        result = model.predict([features])[0]
        status = 'Phishing' if result == 1 else 'Legitimate'

        # Update usage & save history
        from datetime import datetime
        users_table.update_item(
            Key={'email': user['email']},
            UpdateExpression='SET requests_made = requests_made + :inc',
            ExpressionAttributeValues={':inc': 1}
        )
        history_table.put_item(Item={
            'user_email': user['email'], 'created_at': datetime.utcnow().isoformat(),
            'url': url, 'result': status
        })

        return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': json.dumps({
            'url': url, 'result': status,
            'remaining': 100 - int(user.get('requests_made', 0)) - 1
        })}
    except Exception as e:
        return {'statusCode': 500, 'headers': CORS_HEADERS, 'body': json.dumps({'error': str(e)})}
```

### 5. Package and Deploy Lambdas

```bash
# For each function
cd lambda
zip register.zip register.py
zip verify_otp.zip verify_otp.py
zip predict.zip predict.py

ROLE_ARN="arn:aws:iam::976193236457:role/phishguard-lambda-role"
LAYER_ARN=$(aws lambda list-layer-versions --layer-name phishguard-ml-layer --query 'LayerVersions[0].LayerVersionArn' --output text)

aws lambda create-function --function-name phishguard-register \
  --runtime python3.11 --handler register.lambda_handler \
  --zip-file fileb://register.zip --role $ROLE_ARN --timeout 30

aws lambda create-function --function-name phishguard-verify-otp \
  --runtime python3.11 --handler verify_otp.lambda_handler \
  --zip-file fileb://verify_otp.zip --role $ROLE_ARN --timeout 10

aws lambda create-function --function-name phishguard-predict \
  --runtime python3.11 --handler predict.lambda_handler \
  --zip-file fileb://predict.zip --role $ROLE_ARN --timeout 30 \
  --layers $LAYER_ARN
```

### 6. Create API Gateway (HTTP API)

```bash
# Create HTTP API
API_ID=$(aws apigatewayv2 create-api \
  --name phishguard-api \
  --protocol-type HTTP \
  --cors-configuration AllowOrigins='*',AllowMethods='POST,OPTIONS',AllowHeaders='Content-Type,Authorization' \
  --query 'ApiId' --output text)

# Create integrations for each Lambda
for FUNC in phishguard-register phishguard-verify-otp phishguard-predict; do
  FUNC_ARN=$(aws lambda get-function --function-name $FUNC --query 'Configuration.FunctionArn' --output text)

  INTEGRATION_ID=$(aws apigatewayv2 create-integration \
    --api-id $API_ID \
    --integration-type AWS_PROXY \
    --integration-uri $FUNC_ARN \
    --payload-format-version 2.0 \
    --query 'IntegrationId' --output text)

  # Add Lambda permission
  aws lambda add-permission --function-name $FUNC \
    --statement-id apigateway-invoke \
    --action lambda:InvokeFunction \
    --principal apigateway.amazonaws.com \
    --source-arn "arn:aws:execute-api:us-east-1:976193236457:${API_ID}/*"
done

# Create routes
aws apigatewayv2 create-route --api-id $API_ID --route-key "POST /register" \
  --target "integrations/<register-integration-id>"

aws apigatewayv2 create-route --api-id $API_ID --route-key "POST /verify-otp" \
  --target "integrations/<verify-otp-integration-id>"

aws apigatewayv2 create-route --api-id $API_ID --route-key "POST /predict" \
  --target "integrations/<predict-integration-id>"

# Deploy
aws apigatewayv2 create-stage --api-id $API_ID --stage-name prod --auto-deploy
```

Your API URL will be: `https://<API_ID>.execute-api.us-east-1.amazonaws.com/prod`

---

## Frontend Deployment (S3 + CloudFront)

### 1. Create S3 Bucket

```bash
BUCKET_NAME="phishguard-frontend-$(date +%s)"

aws s3 mb s3://$BUCKET_NAME --region us-east-1

aws s3api put-bucket-policy --bucket $BUCKET_NAME --policy '{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "CloudFrontAccess",
    "Effect": "Allow",
    "Principal": {"Service": "cloudfront.amazonaws.com"},
    "Action": "s3:GetObject",
    "Resource": "arn:aws:s3:::'$BUCKET_NAME'/*",
    "Condition": {"StringEquals": {"AWS:SourceArn": "arn:aws:cloudfront::976193236457:distribution/<DIST_ID>"}}
  }]
}'
```

### 2. Update Frontend HTML to Use API Gateway

Update `templates/` to use fetch calls to the API Gateway endpoint instead of form POSTs. Set the API base URL:

```javascript
const API_BASE = "https://<API_ID>.execute-api.us-east-1.amazonaws.com/prod";
```

### 3. Upload Frontend Files

```bash
aws s3 sync templates/ s3://$BUCKET_NAME/ --delete
```

### 4. Create CloudFront Distribution

```bash
# Create Origin Access Control
OAC_ID=$(aws cloudfront create-origin-access-control \
  --origin-access-control-config '{
    "Name": "phishguard-oac",
    "OriginAccessControlOriginType": "s3",
    "SigningBehavior": "always",
    "SigningProtocol": "sigv4"
  }' --query 'OriginAccessControl.Id' --output text)

# Create distribution
aws cloudfront create-distribution \
  --distribution-config '{
    "CallerReference": "phishguard-'$(date +%s)'",
    "Comment": "PhishGuard AI Frontend",
    "DefaultCacheBehavior": {
      "TargetOriginId": "s3-phishguard",
      "ViewerProtocolPolicy": "redirect-to-https",
      "AllowedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]},
      "CachePolicyId": "658327ea-f89d-4fab-a63d-7e88639e58f6",
      "Compress": true
    },
    "Origins": {
      "Quantity": 1,
      "Items": [{
        "Id": "s3-phishguard",
        "DomainName": "'$BUCKET_NAME'.s3.us-east-1.amazonaws.com",
        "S3OriginConfig": {"OriginAccessIdentity": ""},
        "OriginAccessControlId": "'$OAC_ID'"
      }]
    },
    "DefaultRootObject": "home.html",
    "Enabled": true,
    "PriceClass": "PriceClass_100"
  }'
```

### 5. Update S3 Bucket Policy with Distribution ARN

After creation, note the Distribution ID and update the bucket policy's `SourceArn` condition.

---

## Auth Flow (No Cognito)

The auth flow uses the company form + n8n OTP delivery (same pattern as `Automated_Unit_Testing`):

1. User submits **email + name + mobile** on signup/login form
2. `POST /register` Lambda:
   - Fetches Frappe API token from Secrets Manager (`opencrm/frappe-api-key`)
   - Sends OTP to user's email via n8n webhook
   - Stores OTP in DynamoDB
3. User enters OTP on verification form
4. `POST /verify-otp` Lambda:
   - Validates OTP against DynamoDB
   - Returns session token
5. Frontend stores token in `localStorage` and sends as `Authorization` header on subsequent requests

---

## Post-Deployment Checklist

- [ ] Verify Secrets Manager access from Lambda
- [ ] Test n8n webhook delivers OTP emails
- [ ] Confirm CloudFront serves `home.html` as default root
- [ ] Invalidate CloudFront cache after frontend updates: `aws cloudfront create-invalidation --distribution-id <DIST_ID> --paths "/*"`
- [ ] Set up CloudWatch alarms for Lambda errors
- [ ] Enable WAF on API Gateway if needed

---

## Update Deployment

```bash
# Backend: update a Lambda function
zip predict.zip predict.py
aws lambda update-function-code --function-name phishguard-predict --zip-file fileb://predict.zip

# Frontend: sync and invalidate
aws s3 sync templates/ s3://$BUCKET_NAME/ --delete
aws cloudfront create-invalidation --distribution-id <DIST_ID> --paths "/*"
```
