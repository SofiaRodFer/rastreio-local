# Rastreio Local

Track parcels from a private Telegram chat. Register a tracking number, give it an optional label, and receive new carrier updates from Ship24.

## Architecture

```mermaid
flowchart LR
  Chat[Telegram chat] --> Mac[Python service on macOS]
  Mac --> Ship24
  Mac --> SQLite
  Chat --> Worker[Cloudflare Worker]
  Ship24 --> Worker
  Worker --> Queue[Cloudflare Queues]
  Queue --> Consumer[Queue consumer]
  Consumer --> D1
  Consumer --> Chat
```

The local version polls Ship24, stores updates in SQLite, and runs under macOS launchd. The hosted version authenticates provider webhooks and queues them for asynchronous processing. D1 records shipment events and pending alerts so a delivery failure can be retried. Telegram and the database are separate systems, so an alert can be repeated if the bot sends it successfully and stops before recording delivery.

## Run the tests

```sh
python3 -m unittest discover -s tests -v
cd cloud
npm ci
npm test
```

The tests use simulated provider responses and exercise duplicate events, delayed notifications, and retries.

## Use the bot

On macOS with Python 3.10 or later, run `./rastreio instalar` from the repository root and enter your own Telegram bot token and Ship24 key when prompted. Open the pairing link to authorize your private chat. The bot accepts a tracking number by itself. Use `/lista` to list tracked parcels and `/ajuda` for the other commands.

See the [Cloudflare setup and migration guide](cloud/README.md) for the hosted version.
