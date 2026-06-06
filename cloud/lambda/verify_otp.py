import json
import boto3
import secrets

dynamodb = boto3.resource('dynamodb')
users_table = dynamodb.Table('phishguard-users')

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Headers': 'Content-Type,Authorization',
    'Access-Control-Allow-Methods': 'OPTIONS,POST'
}


def lambda_handler(event, context):
    if event.get('httpMethod') == 'OPTIONS':
        return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': ''}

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
            'user': {
                'email': email,
                'name': user.get('name'),
                'api_key': user.get('api_key'),
                'requests_made': int(user.get('requests_made', 0))
            }
        })}
    except Exception as e:
        return {'statusCode': 500, 'headers': CORS_HEADERS, 'body': json.dumps({'error': str(e)})}
