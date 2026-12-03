# Rastreio Local

Envie o código de rastreio ao seu bot do Telegram. O Mac consulta o Ship24 a cada hora e manda as novas movimentações na mesma conversa. O histórico fica em SQLite no Mac, e o serviço inicia em segundo plano após o login. Pode fechar o Terminal e o navegador.

## Ativar no Mac

1. No Telegram, abra [@BotFather](https://t.me/BotFather), use `/newbot` e copie o token. [Guia do Telegram](https://core.telegram.org/bots/tutorial#obtain-your-bot-token)
2. No [painel do Ship24](https://dashboard.ship24.com/), ative o plano gratuito **Tracking API and Webhook** por envio e copie a chave de API. O plano gratuito inclui 10 novos envios por mês e a leitura das atualizações dos envios cadastrados. [Planos](https://help.ship24.com/en/article/ship24-pricing-and-plans-explained-425d9d/) · [Chave de API](https://docs.ship24.com/getting-started)
3. Rode no Terminal e informe as duas chaves quando solicitado. A digitação fica oculta.

   ```sh
   cd "$HOME/Documents/projetos/rastreio-local"
   ./rastreio instalar
   ```

4. Abra o link de pareamento que aparecer no Terminal e toque em **Iniciar**. O bot vai confirmar a ativação na conversa privada. Envie o primeiro código de rastreio.

Requer macOS com Python 3.10 ou posterior. Usa a biblioteca padrão do Python e o agendador nativo do macOS.

## Comandos do Telegram

| Comando | O que faz |
| --- | --- |
| Enviar só o código | Cadastra a encomenda. |
| `/acompanhar CÓDIGO Nome opcional` | Cadastra a encomenda com um nome. |
| `/lista` | Mostra o status e o último local informado de cada encomenda. |
| `/status NOME` ou `/status CÓDIGO` | Mostra as últimas movimentações salvas. |
| `/checar NOME` ou `/checar CÓDIGO` | Busca os dados disponíveis no Ship24 naquele momento. |
| `/pausar NOME` ou `/pausar CÓDIGO` | Suspende consultas e avisos para essa encomenda. |
| `/retomar NOME` ou `/retomar CÓDIGO` | Volta a consultar e avisa sobre as movimentações encontradas desde a pausa. |
| `/ajuda` | Mostra os comandos. |

Use o nome completo que você cadastrou, como em `/checar Livro de Exemplo`. Se houver mais de uma encomenda com o mesmo nome, use o código. O local exibido vem do registro de rastreio da transportadora.

Se já houver histórico na primeira consulta, o bot avisa sobre a movimentação mais recente. Nas consultas seguintes, ele avisa sobre os novos eventos encontrados. Quando o envio consta como entregue, o acompanhamento termina e o histórico fica disponível em `/status`.

## Funcionamento

- O Ship24 atualiza os dados no ritmo da transportadora. A checagem horária consulta o que já está disponível. [Como o Ship24 atualiza as encomendas](https://docs.ship24.com/trackers)
- Quando o Mac está em repouso, o serviço pausa. Se passou da hora agendada, ele volta a consultar quando o Mac acorda e recupera a conexão. [Repouso no macOS](https://support.apple.com/pt-br/guide/mac-help/mh10330/mac)
- O código de rastreio vai para o Ship24. O nome opcional e os avisos aparecem na conversa do Telegram. O bot só aceita comandos da conversa associada durante a instalação.
- O histórico, as chaves e os registros de atividade ficam em `~/Library/Application Support/Rastreio Local`, em uma pasta acessível apenas à sua conta do macOS.

## Gerenciar o serviço

- `./rastreio status` mostra o estado do serviço e onde encontrar o registro de atividade.
- `./rastreio parar` encerra o processo até você iniciar manualmente ou fazer login de novo.
- `./rastreio iniciar` carrega novamente o serviço.
- `./rastreio atualizar` aplica a versão atual do projeto ao serviço instalado.
- `./rastreio instalar` permite configurar ou trocar as chaves. Pressione Enter para conservar cada chave que quiser manter. Use uma chave da mesma conta Ship24 para continuar consultando os envios já cadastrados.

Para rodar os testes locais, use `python3 -m unittest discover -s tests -v`.

## Versão hospedada

A versão em [`cloud/`](cloud/) usa Cloudflare Workers, D1 e Queues. Ela recebe webhooks do Telegram e do Ship24 e preserva os comandos e o acompanhamento por nome. O comando `/checar` continua disponível para uma consulta manual ao Ship24. [Publicação e migração](cloud/README.md)
