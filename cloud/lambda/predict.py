import json
import boto3
import pickle
import sys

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
    if event.get('httpMethod') == 'OPTIONS':
        return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': ''}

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
        requests_made = int(user.get('requests_made', 0))
        if requests_made >= 100:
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
            'user_email': user['email'],
            'created_at': datetime.utcnow().isoformat(),
            'url': url, 'result': status
        })

        return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': json.dumps({
            'url': url, 'result': status,
            'remaining': 100 - requests_made - 1
        })}
    except Exception as e:
        return {'statusCode': 500, 'headers': CORS_HEADERS, 'body': json.dumps({'error': str(e)})}
