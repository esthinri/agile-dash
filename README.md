# Agile Pulse - Dashboard de Metricas Ageis

Dashboard em Python com:
- Login via Google OAuth
- Integracao com Azure DevOps
- Filtro por projeto e board
- Tempo em cada coluna por task/historia
- Historico padrao de 3 meses (90 dias)

## Requisitos

- Python 3.11+
- Conta Google Cloud para configurar OAuth
- Azure DevOps PAT com permissao de leitura de Work Items e Boards

## Configuracao

1. Crie e ative um ambiente virtual.

2. Instale dependencias:

```bash
pip install -r requirements.txt
```

3. Crie o arquivo `.env` a partir de `.env.example` e preencha:

```env
FLASK_SECRET_KEY=troque-esta-chave

GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
# Leave blank to use the current host automatically, or set the exact URI registered in Google Cloud
OAUTH_REDIRECT_URI=
# Local admin access for development only
ADMIN_USERNAME=admin
ADMIN_PASSWORD=adm!n
ALLOWED_EMAIL_DOMAIN=

AZDO_ORG=nome-da-sua-organizacao
AZDO_PAT=seu-token
AZDO_API_VERSION=7.1
MAX_WORK_ITEMS=200
```

## Executar

```bash
python run.py
```

Acesse: `http://localhost:8000`

## Como Funciona

- O usuario autentica com Google.
- Ou pode entrar com o usuario local `admin` e a senha `adm!n` para desenvolvimento.
- A aplicacao lista projetos e boards no Azure DevOps.
- Voce escolhe projeto, board e intervalo de datas.
- A aplicacao consulta Work Items alterados no periodo.
- Para cada item, analisa revisoes (`System.State` + `System.ChangedDate`) e calcula tempo por estado.
- Estados sao mapeados para colunas do board e exibidos em dias.

## Observacoes Importantes

- No Google Cloud Console, cadastre o redirect URI exato que voce vai usar localmente, por exemplo:
	- `http://localhost:8000/auth/callback`
	- ou `http://127.0.0.1:8000/auth/callback`
- Se `OAUTH_REDIRECT_URI` ficar vazio, a aplicacao usa automaticamente o host atual do navegador para montar o callback.
- Se o erro citar `localhost`, teste abrir o app em `http://127.0.0.1:8000` e cadastre esse mesmo URI no Google Cloud Console.
- O calculo de tempo por coluna depende do historico de revisoes disponivel no Azure DevOps.
- Work items processados sao limitados por `MAX_WORK_ITEMS` para preservar performance.
- Se seus tipos de item forem diferentes, ajuste a lista `DEFAULT_WORK_ITEM_TYPES` em `app/metrics.py`.