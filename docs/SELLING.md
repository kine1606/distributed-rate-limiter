# Run the product for merchants

How to put the rate limiter on one server and sell it to people who own an API. The merchant's side is in the
[merchant guide](MERCHANT_GUIDE.md).

## What you need

| | |
| --- | --- |
| A server | Linux with Docker, 2 GB of memory, ports 80 and 443 open. Any provider works. AWS is not required. |
| A domain | An `A` record that points at the server. Do not add an `AAAA` record: over IPv6 Docker can hide the caller's address, and then all callers share one limit on failed sign-ins. |
| A place for backups | Not on the same server |

Choose a server near your merchants. Each of their calls waits for one trip to it and back.

## Start it

```bash
RL_DOMAIN=limits.example.com scripts/merchants.sh up
```

This starts Redis, the limiter, the portal and API, the alert sender, the monthly invoices, and an HTTPS proxy that
gets its own certificate. The secrets go to `~/.local/state/rl-merchants.env`. Keep a copy of that file.

The first start compiles the limiter, which is slow on a small server and can run out of memory there. It is easier to
build on your computer (`RL_DOMAIN=<domain> scripts/merchants.sh compose build`) and send the images before the first `up`:

```bash
docker save rl-limiter:local rl-manage:local | gzip | ssh <server> 'gunzip | docker load'
```

## Sell to a merchant

1. Agree on the price and take the payment yourself, for example by bank transfer. There is no checkout.
2. Create the merchant with the checks a second that they pay for:
   ```bash
   scripts/merchants.sh add weather-api 100
   ```
3. Send them the address, both keys (through a safe channel, they are shown once) and the [guide](MERCHANT_GUIDE.md).

A merchant above its rate is refused at once, so it cannot slow down the others. This rate is a simple way to make price
levels. It does not count or bill the checks for you.

## Look after it

| Task | Command |
| --- | --- |
| Back up, daily from cron | `scripts/merchants.sh backup <folder>`, then copy the file off the server |
| Move to a new server | `RL_DOMAIN=... scripts/merchants.sh restore <file>`, then `up` |
| Update | `git pull`, `scripts/merchants.sh compose build`, `scripts/merchants.sh up` |
| See the log | `scripts/merchants.sh compose logs limiter` |
| Take back a merchant's check keys | `DELETE /v1/merchants/<id>/check-keys` on `127.0.0.1:8099`, with `RL_ADMIN_TOKEN` |

A backup holds the merchants' data and the secrets of their webhooks. Store it as carefully as the settings file.

The operator's calls work only from the server itself, on `127.0.0.1:8099` (its page is `/docs`). The proxy answers
`404` to them from outside, even with the right token.

## What it does not do yet

- **Take payments.** The payment code is a sandbox with test cards. The proxy blocks it, and the monthly invoices
  charge nobody.
- **Survive the loss of the server.** It is one server. When it is down, merchants' APIs continue without counting, if
  they follow the guide. After a loss you go back to the last backup.
- **Show refused calls,** to you or to the merchant.
- **Free the memory of users who are gone.**

It was tested on one computer with [`tests/eval/merchants_check.sh`](../tests/eval/merchants_check.sh), and for one hour
with the [Slug API](../examples/slug-api/README.md). It has not run on a public server or for several days.
