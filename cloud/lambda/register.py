import json
import boto3
import uuid
import functools
import random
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
    if event.get('httpMethod') == 'OPTIONS':
        return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': ''}

    try:
        body = json.loads(event['body'])
        email = body['email']
        name = body['name']
        mobile = body.get('mobile', '')

        otp = str(random.randint(100000, 999999))

        # Send OTP via n8n webhook
        try:
            import urllib3
            http = urllib3.PoolManager()
            http.request('POST',
                'https://n8n.digitransolutions.in/webhook/digitranva-lead-intake',
                headers={'Content-Type': 'application/json', 'Authorization': get_frappe_api_token()},
                body=json.dumps({
                    'first_name': name.split()[0] if name.split() else name,
                    'last_name': ' '.join(name.split()[1:]) if len(name.split()) > 1 else '',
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

        return {
            'statusCode': 200, 'headers': CORS_HEADERS,
            'body': json.dumps({'requiresOTP': True, 'message': 'OTP sent to email'})
        }
    except Exception as e:
        return {'statusCode': 500, 'headers': CORS_HEADERS, 'body': json.dumps({'error': str(e)})}
