# Rastreio Local na Cloudflare

O Worker recebe os webhooks do Telegram e do Ship24, verifica a autenticação e põe os eventos na fila. O consumidor processa um evento por vez. O D1 armazena as encomendas e movimentações e identifica eventos já enviados. O Ship24 consulta as transportadoras automaticamente. O Worker consulta o Ship24 no cadastro e ao receber `/checar`.

## Publicar

Requer Node.js 24 ou posterior e uma conta Cloudflare com Workers, D1 e Queues. Na pasta `cloud`, execute `npm ci` e `npm test`. Autorize o Wrangler com `npx wrangler login`.

1. Crie um banco D1 chamado `rastreio-local` e as filas `rastreio-local-eventos` e `rastreio-local-falhas`. Copie `wrangler.jsonc` para `wrangler.deploy.jsonc` e preencha o ID do banco.
2. Aplique o esquema com `npx wrangler d1 migrations apply DB --remote --config wrangler.deploy.jsonc`.
3. Publique com `npm run deploy -- --secrets-file /caminho/privado/secrets.json`. Mantenha esse arquivo fora do repositório. Use as seguintes chaves no JSON.

   | Chave | Valor |
   | --- | --- |
   | `TELEGRAM_BOT_TOKEN` | Token do bot existente |
   | `BOT_CHAT_ID` | ID da conversa privada como texto |
   | `SHIP24_API_KEY` | Chave do Ship24 usada pelo bot |
   | `SHIP24_WEBHOOK_SECRET` | Segredo exibido na tela de webhooks do Ship24 |
   | `TELEGRAM_WEBHOOK_SECRET` | Segredo aleatório exclusivo para o webhook do Telegram |

4. Confira `GET /health` e `HEAD /webhooks/ship24` no endereço HTTPS do Worker. No painel do Ship24, teste o endereço terminado em `/webhooks/ship24` com um código fictício.

## Trocar o bot local pelo hospedado

1. Pare o processo do Mac com `./rastreio parar` na raiz do repositório. Em seguida, na pasta `cloud`, execute `python3 migrate_local.py --remote`. O script usa os identificadores existentes do Ship24 e importa o histórico sem recadastrar encomendas.
2. No painel do Ship24, salve o endereço do webhook testado. No Telegram, configure `setWebhook` com o endereço terminado em `/webhooks/telegram`, `secret_token` igual a `TELEGRAM_WEBHOOK_SECRET`, `allowed_updates` com apenas `message` e `max_connections` igual a 1. Preserve os comandos pendentes.
3. Confirme o endereço via `getWebhookInfo` e teste o bot pelo Telegram. Consulte uma vez as encomendas ativas com `/checar` para sincronizar os eventos que possam ter ocorrido durante a troca.
4. Desative a inicialização automática do processo local com `launchctl disable "gui/$(id -u)/local.rastreio.telegram"`.

Para voltar temporariamente ao Mac, remova os webhooks no Telegram e no Ship24, reative o agente com `launchctl enable "gui/$(id -u)/local.rastreio.telegram"` e execute `./rastreio iniciar`. O SQLite local guarda a cópia anterior à troca. Encomendas cadastradas após a migração ficam no D1 e precisam ser copiadas para o Mac se forem necessárias no modo local.

A fila de falhas conserva as mensagens que esgotaram as tentativas pelo período de retenção do plano. O D1 mantém os avisos ainda pendentes para as encomendas que já tiveram o evento gravado.
