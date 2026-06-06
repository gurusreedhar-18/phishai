import json
import boto3

dynamodb = boto3.resource('dynamodb')
users_table = dynamodb.Table('phishguard-users')
history_table = dynamodb.Table('phishguard-url-history')

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Headers': 'Content-Type,Authorization',
    'Access-Control-Allow-Methods': 'OPTIONS,GET,DELETE'
}


def lambda_handler(event, context):
    if event.get('httpMethod') == 'OPTIONS':
        return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': ''}

    token = event.get('headers', {}).get('authorization', '')

    from boto3.dynamodb.conditions import Attr, Key
    response = users_table.scan(FilterExpression=Attr('session_token').eq(token))
    items = response.get('Items', [])
    if not items:
        return {'statusCode': 401, 'headers': CORS_HEADERS, 'body': json.dumps({'error': 'Unauthorized'})}

    user = items[0]
    method = event.get('httpMethod', 'GET')

    if method == 'DELETE':
        # Clear history
        history = history_table.query(KeyConditionExpression=Key('user_email').eq(user['email']))
        with history_table.batch_writer() as batch:
            for item in history.get('Items', []):
                batch.delete_item(Key={'user_email': item['user_email'], 'created_at': item['created_at']})
        return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': json.dumps({'message': 'History cleared'})}

    # GET history
    history = history_table.query(
        KeyConditionExpression=Key('user_email').eq(user['email']),
        ScanIndexForward=False
    )

    return {'statusCode': 200, 'headers': CORS_HEADERS, 'body': json.dumps({
        'history': [{'url': i['url'], 'result': i['result'], 'created_at': i['created_at']}
                    for i in history.get('Items', [])]
    })}
