import datetime
import json
from unittest.mock import patch, MagicMock

import jwt
from botocore.exceptions import ClientError

import lambda_function as lf


# ---------------------------------------------------------------------------
# Validators
# ---------------------------------------------------------------------------

def test_validar_cpf_valid():
    # CPF numericamente valido (digitos verificadores corretos)
    assert lf.validar_cpf('529.982.247-25') is True


def test_validar_cpf_wrong_length():
    assert lf.validar_cpf('123') is False


def test_validar_cpf_all_same_digits():
    assert lf.validar_cpf('111.111.111-11') is False


def test_validar_cpf_bad_check_digits():
    # Mesmo comprimento, digitos verificadores errados
    assert lf.validar_cpf('123.456.789-00') is False


def test_validar_cpf_1_only_checks_length():
    assert lf.validar_cpf_1('529.982.247-25') is True
    assert lf.validar_cpf_1('123') is False


def test_validar_email_1_valid():
    assert lf.validar_email_1('fulano@example.com') is True


def test_validar_email_1_invalid():
    assert lf.validar_email_1('nao-eh-email') is False
    assert lf.validar_email_1('fulano@') is False


def test_validar_nome_1_valid():
    assert lf.validar_nome_1('João da Silva') is True


def test_validar_nome_1_invalid():
    assert lf.validar_nome_1('João123') is False
    assert lf.validar_nome_1('João_Silva!') is False


# ---------------------------------------------------------------------------
# verify_jwt
# ---------------------------------------------------------------------------

def test_verify_jwt_valid_token():
    payload = {
        'cpf': '52998224725',
        'exp': datetime.datetime.utcnow() + datetime.timedelta(minutes=2),
    }
    token = jwt.encode(payload, lf.SECRET_KEY, algorithm='HS256')
    decoded = lf.verify_jwt(token)
    assert decoded['cpf'] == '52998224725'


def test_verify_jwt_expired_token():
    payload = {
        'cpf': '52998224725',
        'exp': datetime.datetime.utcnow() - datetime.timedelta(minutes=2),
    }
    token = jwt.encode(payload, lf.SECRET_KEY, algorithm='HS256')
    result = lf.verify_jwt(token)
    assert result == {'error': 'Token expired'}


def test_verify_jwt_invalid_token():
    result = lf.verify_jwt('not-a-real-token')
    assert result == {'error': 'Invalid token'}


# ---------------------------------------------------------------------------
# gerar_token_jwt_lambda / lambda_handler routing for /jwt
# ---------------------------------------------------------------------------

def test_lambda_handler_jwt_route_success():
    event = {
        'resource': '/jwt',
        'httpMethod': 'POST',
        'body': json.dumps({'cpf': '529.982.247-25'}),
    }
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 200
    body = json.loads(response['body'])
    assert 'token' in body
    decoded = jwt.decode(body['token'], lf.SECRET_KEY, algorithms=['HS256'])
    assert decoded['cpf'] == '52998224725'


def test_lambda_handler_jwt_route_missing_body():
    event = {'resource': '/jwt', 'httpMethod': 'POST'}
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 400
    assert 'body' in json.loads(response['body'])['message']


def test_lambda_handler_jwt_route_invalid_json_body():
    event = {'resource': '/jwt', 'httpMethod': 'POST', 'body': 'not-json'}
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 400
    assert 'invalido' in json.loads(response['body'])['message']


def test_lambda_handler_jwt_route_invalid_cpf():
    event = {
        'resource': '/jwt',
        'httpMethod': 'POST',
        'body': json.dumps({'cpf': '123'}),
    }
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 400


# ---------------------------------------------------------------------------
# lambda_handler routing when resource does not match any known route
# ---------------------------------------------------------------------------

def test_lambda_handler_unmatched_route_returns_404():
    event = {'resource': '/unknown', 'httpMethod': 'POST'}
    assert lf.lambda_handler(event, None)['statusCode'] == 404


def test_lambda_handler_missing_resource_key_raises_keyerror():
    event = {'httpMethod': 'POST'}
    try:
        lf.lambda_handler(event, None)
        assert False, 'expected KeyError'
    except KeyError:
        pass


# ---------------------------------------------------------------------------
# salvar_cliente_lambda / lambda_handler routing for /cliente (POST)
# ---------------------------------------------------------------------------

def _valid_token():
    payload = {
        'cpf': '52998224725',
        'exp': datetime.datetime.utcnow() + datetime.timedelta(minutes=2),
    }
    return jwt.encode(payload, lf.SECRET_KEY, algorithm='HS256')


@patch('lambda_function.dynamodb')
def test_lambda_handler_cliente_route_success(mock_dynamodb):
    mock_table = MagicMock()
    mock_dynamodb.Table.return_value = mock_table

    event = {
        'resource': '/cliente',
        'httpMethod': 'POST',
        'headers': {'Authorization': f'Bearer {_valid_token()}'},
        'body': json.dumps({
            'cpf': '529.982.247-25',
            'email': 'fulano@example.com',
            'nome': 'Fulano de Tal',
        }),
    }
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 200
    mock_table.put_item.assert_called_once()


@patch('lambda_function.dynamodb')
def test_salvar_cliente_lambda_no_token(mock_dynamodb):
    event = {'resource': '/cliente', 'httpMethod': 'POST', 'headers': {}}
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 401


@patch('lambda_function.dynamodb')
def test_salvar_cliente_lambda_invalid_token(mock_dynamodb):
    event = {
        'resource': '/cliente',
        'httpMethod': 'POST',
        'headers': {'Authorization': 'Bearer not-a-real-token'},
    }
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 401


@patch('lambda_function.dynamodb')
def test_salvar_cliente_lambda_missing_fields(mock_dynamodb):
    event = {
        'resource': '/cliente',
        'httpMethod': 'POST',
        'headers': {'Authorization': f'Bearer {_valid_token()}'},
        'body': json.dumps({'cpf': '529.982.247-25'}),
    }
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 400


@patch('lambda_function.dynamodb')
def test_salvar_cliente_lambda_already_exists(mock_dynamodb):
    mock_table = MagicMock()
    mock_table.put_item.side_effect = ClientError(
        {'Error': {'Code': 'ConditionalCheckFailedException', 'Message': 'exists'}}, 'PutItem')
    mock_dynamodb.Table.return_value = mock_table

    event = {
        'resource': '/cliente',
        'httpMethod': 'POST',
        'headers': {'Authorization': f'Bearer {_valid_token()}'},
        'body': json.dumps({
            'cpf': '529.982.247-25',
            'email': 'fulano@example.com',
            'nome': 'Fulano de Tal',
        }),
    }
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 400
    body = json.loads(response['body'])
    assert 'cadastrado' in body['message']


# ---------------------------------------------------------------------------
# pegar_cliente_lambda / lambda_handler routing for /cliente/{cpf} (GET)
# ---------------------------------------------------------------------------

@patch('lambda_function.dynamodb')
def test_lambda_handler_get_cliente_found(mock_dynamodb):
    mock_table = MagicMock()
    mock_table.get_item.return_value = {'Item': {'cpf': '52998224725', 'nome': 'Fulano'}}
    mock_dynamodb.Table.return_value = mock_table

    event = {
        'resource': '/cliente/{cpf}',
        'httpMethod': 'GET',
        'pathParameters': {'cpf': '529.982.247-25'},
    }
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 200
    body = json.loads(response['body'])
    assert body['cpf'] == '52998224725'


@patch('lambda_function.dynamodb')
def test_lambda_handler_get_cliente_not_found(mock_dynamodb):
    mock_table = MagicMock()
    mock_table.get_item.return_value = {}
    mock_dynamodb.Table.return_value = mock_table

    event = {
        'resource': '/cliente/{cpf}',
        'httpMethod': 'GET',
        'pathParameters': {'cpf': '52998224725'},
    }
    response = lf.lambda_handler(event, None)
    assert response['statusCode'] == 404


# ---------------------------------------------------------------------------
# F2: CPF normalizado, token do mesmo CPF, entradas malformadas
# ---------------------------------------------------------------------------

def _evento_cliente(headers, body):
    return {'resource': '/cliente', 'httpMethod': 'POST', 'headers': headers, 'body': body}


_BODY_VALIDO = json.dumps({
    'cpf': '529.982.247-25', 'email': 'fulano@example.com', 'nome': 'Fulano de Tal'})


@patch('lambda_function.dynamodb')
def test_salvar_cliente_grava_cpf_normalizado(mock_dynamodb):
    mock_table = MagicMock()
    mock_dynamodb.Table.return_value = mock_table

    response = lf.lambda_handler(
        _evento_cliente({'Authorization': f'Bearer {_valid_token()}'}, _BODY_VALIDO), None)

    assert response['statusCode'] == 200
    assert mock_table.put_item.call_args.kwargs['Item']['cpf'] == '52998224725'


@patch('lambda_function.dynamodb')
def test_salvar_cliente_token_de_outro_cpf_retorna_401(mock_dynamodb):
    outro = jwt.encode({'cpf': '11144477735', 'exp': datetime.datetime.utcnow()
                        + datetime.timedelta(minutes=2)}, lf.SECRET_KEY, algorithm='HS256')

    response = lf.lambda_handler(
        _evento_cliente({'Authorization': f'Bearer {outro}'}, _BODY_VALIDO), None)

    assert response['statusCode'] == 401
    mock_dynamodb.Table.return_value.put_item.assert_not_called()


@patch('lambda_function.dynamodb')
def test_salvar_cliente_authorization_malformado_retorna_401(mock_dynamodb):
    for valor in ['Bearer', 'Token abc', '', 'Bearer a b']:
        response = lf.lambda_handler(_evento_cliente({'authorization': valor}, _BODY_VALIDO), None)
        assert response['statusCode'] == 401, valor


@patch('lambda_function.dynamodb')
def test_salvar_cliente_body_nulo_retorna_400(mock_dynamodb):
    for body in [None, 'null', '[]', 'not-json']:
        response = lf.lambda_handler(
            _evento_cliente({'Authorization': f'Bearer {_valid_token()}'}, body), None)
        assert response['statusCode'] == 400, body


@patch('lambda_function.dynamodb')
def test_get_cliente_cpf_invalido_retorna_400(mock_dynamodb):
    event = {'resource': '/cliente/{cpf}', 'httpMethod': 'GET', 'pathParameters': {'cpf': '123'}}
    assert lf.lambda_handler(event, None)['statusCode'] == 400
    mock_dynamodb.Table.return_value.get_item.assert_not_called()


# ---------------------------------------------------------------------------
# F2: authorizer TOKEN do API Gateway
# ---------------------------------------------------------------------------

_METHOD_ARN = 'arn:aws:execute-api:us-east-1:123456789012:abc123/dev/POST/api/v1/pedidos'


def _evento_authorizer(token):
    return {'type': 'TOKEN', 'authorizationToken': token, 'methodArn': _METHOD_ARN}


def test_authorizer_token_valido_permite_todo_o_stage():
    resposta = lf.lambda_handler(_evento_authorizer(f'Bearer {_valid_token()}'), None)

    statement = resposta['policyDocument']['Statement'][0]
    assert statement['Effect'] == 'Allow'
    assert statement['Resource'] == 'arn:aws:execute-api:us-east-1:123456789012:abc123/dev/*/*'
    assert resposta['principalId'] == '52998224725'
    assert resposta['context'] == {'cpf': '52998224725'}


def test_authorizer_nega_token_ausente_malformado_ou_expirado():
    expirado = jwt.encode({'cpf': '52998224725', 'exp': datetime.datetime.utcnow()
                           - datetime.timedelta(minutes=1)}, lf.SECRET_KEY, algorithm='HS256')
    sem_cpf = jwt.encode({'exp': datetime.datetime.utcnow() + datetime.timedelta(minutes=1)},
                         lf.SECRET_KEY, algorithm='HS256')
    for token in ['', 'Bearer', f'Token {_valid_token()}', f'Bearer {expirado}',
                  'Bearer lixo', f'Bearer {sem_cpf}']:
        try:
            lf.lambda_handler(_evento_authorizer(token), None)
            assert False, f'esperava Unauthorized para {token!r}'
        except Exception as e:  # pylint: disable=broad-exception-caught
            assert str(e) == 'Unauthorized'


# ---------------------------------------------------------------------------
# F2: segredo do JWT vem do Secrets Manager quando JWT_SECRET_ARN existe
# ---------------------------------------------------------------------------

@patch('lambda_function.boto3')
def test_segredo_jwt_lido_do_secrets_manager(mock_boto3, monkeypatch):
    monkeypatch.setenv('JWT_SECRET_ARN', 'arn:aws:secretsmanager:us-east-1:1:secret:jwt')
    mock_boto3.client.return_value.get_secret_value.return_value = {'SecretString': 's3cr3t'}

    assert lf._carregar_segredo_jwt() == 's3cr3t'  # pylint: disable=protected-access
    mock_boto3.client.assert_called_once_with('secretsmanager')


def test_segredo_jwt_sem_arn_usa_env(monkeypatch):
    monkeypatch.delenv('JWT_SECRET_ARN', raising=False)
    monkeypatch.setenv('JWT_SECRET', 'local')
    assert lf._carregar_segredo_jwt() == 'local'  # pylint: disable=protected-access
