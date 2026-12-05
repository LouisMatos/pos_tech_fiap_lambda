import datetime
import json
import os
import re

import boto3
import jwt
from botocore.exceptions import ClientError

# Inicializa o cliente do DynamoDB
dynamodb = boto3.resource('dynamodb')

# Nome da tabela varia por ambiente (Customers-dev/hom/prod) - ver pos_tech_fiap_db/envs
TABLE_NAME = os.environ['DYNAMODB_TABLE_NAME']


def _carregar_segredo_jwt():
    # Na AWS o segredo vem do Secrets Manager (JWT_SECRET_ARN), lido uma vez no
    # cold start. JWT_SECRET em env fica para testes/local. Sem nenhum dos dois
    # falha explicito: nao existe default inseguro.
    arn = os.environ.get('JWT_SECRET_ARN')
    if arn:
        return boto3.client('secretsmanager').get_secret_value(SecretId=arn)['SecretString']
    return os.environ['JWT_SECRET']


SECRET_KEY = _carregar_segredo_jwt()


def _resposta(status, mensagem):
    return {'statusCode': status, 'body': json.dumps({'message': mensagem})}


def normalizar_cpf(cpf):
    return re.sub('[^0-9]', '', cpf or '')


def lambda_handler(event, context):  # pylint: disable=unused-argument
    # Mesma funcao atende o authorizer TOKEN do API Gateway (rotas do EKS)
    if event.get('type') == 'TOKEN':
        return autorizar(event)

    # Extrai a rota e o método HTTP do evento
    rota = event['resource']
    metodo_http = event['httpMethod']

    # Imprime a rota e o método HTTP
    print(f'Rota: {rota}, Método HTTP: {metodo_http}')

    # Verifica se a rota contém "/jwt" e o método é "POST"
    if "/jwt" in rota and metodo_http == "POST":
        # Chama o método gerar_token_jwt_lambda e retorna a resposta
        return gerar_token_jwt_lambda(event)

    # Verifica se a rota contém "/cliente" e o método é "POST"
    if "/cliente" in rota and metodo_http == "POST":
        # Chama o método pegar_cliente_lambda e retorna a resposta
        return salvar_cliente_lambda(event)

    # Verifica se a rota contém "/cliente/{cpf}" e o método é "GET"
    if "/cliente/" in rota and metodo_http == "GET":
        # Chama o método salvar_cliente_lambda e retorna a resposta
        return pegar_cliente_lambda(event)

    # Rota/método sem handler correspondente
    return _resposta(404, 'Rota não encontrada.')


def autorizar(event):
    # Authorizer TOKEN: Allow em todo o stage (o resultado fica em cache por
    # token, entao a policy nao pode depender do metodo/rota da 1a chamada).
    # Qualquer falha vira 401 no API Gateway via Exception('Unauthorized').
    partes = (event.get('authorizationToken') or '').split(' ')
    if len(partes) != 2 or partes[0].lower() != 'bearer':
        raise Exception('Unauthorized')  # pylint: disable=broad-exception-raised
    claims = verify_jwt(partes[1])
    if 'error' in claims or not claims.get('cpf'):
        raise Exception('Unauthorized')  # pylint: disable=broad-exception-raised

    api_arn, stage = event['methodArn'].split('/')[:2]
    return {
        'principalId': claims['cpf'],
        'policyDocument': {
            'Version': '2012-10-17',
            'Statement': [{
                'Action': 'execute-api:Invoke',
                'Effect': 'Allow',
                'Resource': f'{api_arn}/{stage}/*/*',
            }],
        },
        'context': {'cpf': claims['cpf']},
    }


def validar_cpf(cpf):
    # Remove caracteres não numéricos
    cpf = re.sub('[^0-9]', '', cpf)

    # Verifica o tamanho do CPF
    if len(cpf) != 11:
        return False

    # Verifica se todas as entradas no CPF são iguais (inválido)
    if cpf == cpf[0] * len(cpf):
        return False

    # Calcula e verifica os dígitos verificadores
    for i in range(9, 11):
        value = sum((int(cpf[num]) * ((i + 1) - num) for num in range(0, i)))
        digit = ((value * 10) % 11) % 10
        if digit != int(cpf[i]):
            return False
    return True


# Path: src/lambda_gera_jwt.py
def gerar_token_jwt_lambda(event):
    # Verifica se 'body' está presente no evento e se ele é uma string
    if 'body' in event and event['body']:
        try:
            # Tenta carregar o corpo como JSON
            body = json.loads(event['body'])
        except json.JSONDecodeError:
            return {
                'statusCode': 400,
                'body': json.dumps({'message': 'JSON Formato invalido.'})
            }
    else:
        # Retorna um erro se 'body' não estiver presente ou estiver vazio
        return {
            'statusCode': 400,
            'body': json.dumps({'message': 'body de envio vazio.'})
        }

    cpf_usuario = body.get('cpf')
    if not cpf_usuario or not validar_cpf(cpf_usuario):
        return {
            'statusCode': 400,
            'body': json.dumps({'message': 'CPF inválido ou obrigatório.'})
        }

    # Dados a serem incluídos no token (CPF só com dígitos, igual ao gravado)
    payload = {
        'cpf': normalizar_cpf(cpf_usuario),
        'exp': datetime.datetime.utcnow() + datetime.timedelta(minutes=2)
    }

    # Gera o token JWT
    token = jwt.encode(payload, SECRET_KEY, algorithm='HS256')

    # Retorna o token gerado como resposta
    return {
        'statusCode': 200,
        'body': json.dumps({'token': token})
    }

# Path: src/lambda_salva_cliente.py
def pegar_cliente_lambda(event):
    table = dynamodb.Table(TABLE_NAME)

    # Extrai o CPF do parâmetro de caminho da requisição
    cpf = event['pathParameters']['cpf']
    if not validar_cpf(cpf):
        return _resposta(400, 'CPF inválido.')

    # Limpa o CPF para manter apenas dígitos
    cpf = normalizar_cpf(cpf)

    # Busca o cliente pelo CPF
    try:
        response = table.get_item(Key={'cpf': cpf})
        if 'Item' in response:
            # Retorna os dados do cliente encontrado
            return {
                'statusCode': 200,
                'body': json.dumps(response['Item'])
            }
        # Cliente não encontrado
        return {
            'statusCode': 404,
            'body': json.dumps({'message': 'Cliente não encontrado.'})
        }
    except ClientError as e:
        print(e.response['Error']['Message'])
        # Erro ao acessar o DynamoDB
        return {
            'statusCode': 500,
            'body': json.dumps({'message': 'Erro ao buscar informações no banco de dados.'})
        }

def validar_email_1(email):
    regex = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return re.match(regex, email) is not None

def validar_nome_1(nome):
    regex = r'^[A-Za-záàâãéèêíïóôõöúçñÁÀÂÃÉÈÊÍÏÓÔÕÖÚÇÑ ]+$'
    return re.match(regex, nome) is not None

def validar_cpf_1(cpf):
    cpf = re.sub('[^0-9]', '', cpf)  # Remove caracteres não numéricos
    return len(cpf) == 11

def verify_jwt(token):
    try:
        decoded_token = jwt.decode(token, SECRET_KEY, algorithms=['HS256'])
        return decoded_token
    except jwt.ExpiredSignatureError:
        return {'error': 'Token expired'}
    except jwt.InvalidTokenError:
        return {'error': 'Invalid token'}

# Path: src/lambda_salva_cliente.py
def salvar_cliente_lambda(event):
    headers = event.get('headers') or {}
    autorizacao = next(
        (value for key, value in headers.items() if key.lower() == 'authorization'), ''
    )
    partes = (autorizacao or '').split(' ')
    token = partes[1] if len(partes) == 2 and partes[0].lower() == 'bearer' else None

    if not token:
        return {
            'statusCode': 401,
            'body': json.dumps({'message': 'Unauthorized: No token provided'})
        }

    verification_result = verify_jwt(token)
    if 'error' in verification_result:
        return {
            'statusCode': 401,
            'body': json.dumps({'message': verification_result['error']})
        }

    try:
        body = json.loads(event.get('body') or 'null')
    except json.JSONDecodeError:
        body = None
    if not isinstance(body, dict):
        return {
            'statusCode': 400,
            'body': json.dumps({'message': 'Invalid request body or not in JSON format'})
        }

    cpf = body.get('cpf')
    email = body.get('email')
    nome = body.get('nome')

    if not cpf or not email or not nome:
        return {
            'statusCode': 400,
            'body': json.dumps({'message': 'Nome, CPF e e-mail são obrigatórios.'})
        }
    if not validar_cpf(cpf):
        return {
            'statusCode': 400,
            'body': json.dumps({'message': 'CPF inválido. O CPF deve conter 11 dígitos numéricos.'})
        }
    cpf = normalizar_cpf(cpf)
    # Token do /jwt identifica um CPF: só cadastra esse mesmo CPF
    if normalizar_cpf(verification_result.get('cpf')) != cpf:
        return _resposta(401, 'Token não pertence a este CPF.')
    if not validar_email_1(email):
        return {
            'statusCode': 400,
            'body': json.dumps({'message': 'Email Invalido.'})
        }
    if not validar_nome_1(nome):
        return {
            'statusCode': 400,
            'body': json.dumps(
                {'message': 'Nome invalido. O nome não deve conter numeros ou caracteres especiais.'}
            )
        }

    table = dynamodb.Table(TABLE_NAME)
    try:
        # put condicional: 1 chamada no lugar de get_item + put_item
        table.put_item(
            Item={'cpf': cpf, 'nome': nome, 'email': email},
            ConditionExpression='attribute_not_exists(cpf)'
        )
        return {
            'statusCode': 200,
            'body': json.dumps({'message': ' Criado com sucesso.'})
        }
    except ClientError as e:
        if e.response['Error']['Code'] == 'ConditionalCheckFailedException':
            return {
                'statusCode': 400,
                'body': json.dumps({'message': 'CPF já cadastrado.'})
            }
        print(e.response['Error']['Message'])
        return {
            'statusCode': 500,
            'body': json.dumps({'message': 'Error inserting customer into DynamoDB.'})
        }
