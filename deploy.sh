#!/bin/bash
# PhishGuard AI - Deployment Script
# Usage: bash deploy.sh

set -e

REGION="us-east-1"
ACCOUNT_ID="976193236457"
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/phishguard-lambda-role"
BUCKET_NAME="phishguard-frontend-${ACCOUNT_ID}"

echo "=== Packaging Lambda Layer ==="
rm -rf /tmp/phishguard-layer
mkdir -p /tmp/phishguard-layer/python
pip install scikit-learn numpy scipy -t /tmp/phishguard-layer/python/ -q
cp model.pkl /tmp/phishguard-layer/python/
cp feature_extraction.py /tmp/phishguard-layer/python/
cd /tmp/phishguard-layer
zip -r /tmp/phishguard-layer.zip . -q
cd -

LAYER_ARN=$(aws lambda publish-layer-version \
  --layer-name phishguard-ml-layer \
  --zip-file fileb:///tmp/phishguard-layer.zip \
  --compatible-runtimes python3.11 \
  --region $REGION \
  --query 'LayerVersionArn' --output text)
echo "Layer: $LAYER_ARN"

echo "=== Deploying Lambda Functions ==="
cd cloud/lambda

for FUNC in register verify_otp predict history; do
  zip -j /tmp/${FUNC}.zip ${FUNC}.py
  
  if aws lambda get-function --function-name phishguard-${FUNC} --region $REGION 2>/dev/null; then
    aws lambda update-function-code \
      --function-name phishguard-${FUNC} \
      --zip-file fileb:///tmp/${FUNC}.zip \
      --region $REGION --query 'FunctionArn' --output text
  else
    aws lambda create-function \
      --function-name phishguard-${FUNC} \
      --runtime python3.11 \
      --handler ${FUNC}.lambda_handler \
      --zip-file fileb:///tmp/${FUNC}.zip \
      --role $ROLE_ARN \
      --timeout 30 \
      --region $REGION \
      --query 'FunctionArn' --output text
  fi

  # Attach layer to predict function
  if [ "$FUNC" = "predict" ]; then
    aws lambda update-function-configuration \
      --function-name phishguard-predict \
      --layers $LAYER_ARN \
      --region $REGION --query 'FunctionArn' --output text
  fi

  echo "Deployed: phishguard-${FUNC}"
done
cd ../..

echo "=== Deploying Frontend to S3 ==="
aws s3 mb s3://$BUCKET_NAME --region $REGION 2>/dev/null || true
aws s3 sync frontend/ s3://$BUCKET_NAME/ --delete --region $REGION

echo "=== Done ==="
echo "Frontend bucket: $BUCKET_NAME"
echo "Update frontend/config.js with your API Gateway URL"
echo "Create CloudFront distribution pointing to s3://$BUCKET_NAME"
