# Our token API compared with other sellers

This chapter compares our [prepaid token API](TOKEN_API_BUSINESS_PLAN.md) with products already on the market.
Prices and features come from the sellers' own pages, read on December 28, 2026. We did not buy or test the
other products. "Not stated" means the pages we read do not say. The [sources](#sources) are at the end.

## 1. The short answer

- **We cannot win on price.** At $4.99 for 10M credits, a buyer pays about five times OpenAI's own price for the
  same model.
- **Our strong point is the hard limit.** A request that could go over the pack or the daily limit is refused
  before it reaches the AI provider. Several big sellers write that spending can pass their limits.
- **Our best buyer gives a fixed AI budget to somebody else**, such as a teacher, a club or an agency.
  Someone who only wants cheap tokens should buy from OpenAI or OpenRouter.
- **Nobody can buy from us yet.** Payment and AI answers are simulated.

## 2. Who we compared

| Group | Products | What they sell |
| --- | --- | --- |
| Model maker | OpenAI | Its own models, prepaid from $5 |
| Gateways | OpenRouter, Vercel AI Gateway, Cloudflare AI Gateway, Requesty, NanoGPT | Many models through one key and one balance |
| Sellers in Vietnam | FPT AI Factory, GreenNode (before: VNG Cloud) | Hosted models with local payment |
| Software to run yourself | LiteLLM, New API | Tools to build a service like ours |
| Billing tool | Stripe token billing | Metering, a margin on tokens and credit packs for people who sell AI |

OpenRouter announced in August 2026 that it is joining Stripe. A strong gateway and a strong payment company may
soon be one competitor.

## 3. Price

Take 5,000 requests with 1,000 input and 200 output tokens each, on `gpt-6-luna`. That is one of our packs.

| Seller | Added to the model price | These 5,000 requests cost | Smallest first payment |
| --- | --- | ---: | ---: |
| OpenAI | nothing | $1.00 | $5.00 |
| Vercel | nothing, but payment fees may apply | $1.00 | not stated |
| Cloudflare | 5% when buying credits | $1.05 | not stated |
| Requesty | 5% | $1.05 | no minimum |
| OpenRouter | 5.5% when buying credits by card, at least $0.80 | $1.16 | $5.80 |
| NanoGPT | "generally at list prices" | about $1.00 | $1.00 by card |
| **Our pack** | about five times the model price | **$4.99** | **$4.99** |

The OpenRouter figure is for a $5 purchase, where the $0.80 fee is 16%. On larger purchases the fee falls to 5.5%.
We saw this model listed at OpenAI and OpenRouter. For the other gateways the table applies their fee to OpenAI's
price.

Three facts make our price harder to defend:

- OpenAI's smallest purchase is $5, one cent more than our pack, and it buys five times as much use.
- Vercel gives $5 of credit each month on its free tier, for some of its models. FPT gives new users who add $5 by
  card a $20 bonus, valid for 30 days.
- Other models are cheaper still. FPT sells GLM-5.3-Flash at $0.06 for input and $0.20 for output per million
  tokens. Our pack works out at $0.50 and $2.50.

## 4. Budget control

| Product | Limits a buyer can set | What happens at the limit |
| --- | --- | --- |
| OpenAI | Month, for the organization, project or key | "Enforcement is not instantaneous". The prepaid balance can also go below zero. |
| OpenRouter | Day, week or month, for a key or member | Refused. The docs do not say how exact a key limit is when many requests run at once. |
| Vercel | Day, week, month or total, for the team, project, key or user | "The request that crosses the limit can still finish" |
| Cloudflare | A time window, for the gateway, model or user label | "Spend limits are eventually consistent", so a burst can pass the limit |
| NanoGPT | Day, week and month, for each key | "Concurrent requests can go slightly over a limit" |
| LiteLLM | Day, week, month and more, for keys, users and teams | Can go a little over by default. A strict setting refuses the request first. |
| New API | Total for a key, and daily, weekly or monthly for subscriptions | Holds the cost first, but skips the hold for accounts with a large balance |
| **Ours** | Day, for the workspace. **Only our operator can change it.** | Refused before the AI call. The pack and the day are checked together. |

LiteLLM matters here. With its strict setting (version 1.101 or later) it uses the same idea as ours: hold the
highest possible cost, then return what was not used. So our method is rare among the hosted sellers, but it is
not unique.

## 5. Other features

| Feature | Ours | The others |
| --- | --- | --- |
| Models | One | OpenRouter lists more than 800, FPT more than 30 |
| Works with existing OpenAI code | No, it has its own JSON format | Yes at OpenRouter, FPT, GreenNode, LiteLLM and New API |
| Streaming answers | No | Common. OpenRouter documents it. |
| Another provider when one fails | No | Yes at OpenRouter and Vercel |
| Gift | One-time claim link, with rules for refunds and disputes | NanoGPT has invitation links with credit. New API has one-time codes. OpenAI and OpenRouter do not allow credit transfers. |
| Same request sent twice | Charged once, when the client sends the same key. The receipt comes back, but not the lost text. | We found no such feature for text requests on the pages of OpenRouter, Vercel or Cloudflare |
| Cost of each request | Yes, in credits | Yes at OpenRouter |
| Unused paid credits | Planned with no end date | End after one year at OpenAI and Vercel. OpenRouter may end them after one year. No end date at FPT. |
| Refund of unused credits | The code supports it. The sale terms are not decided. | 24 hours at OpenRouter. Normally none at OpenAI and FPT. |
| Local payment in Vietnam | None | VNPAY at FPT, with a VAT invoice. MoMo, ZaloPay and bank transfer at GreenNode. |

## 6. Our strengths

1. **The limit is hard.** One database transaction holds the highest possible cost against the pack, the day and
   our own supplier budget. Two requests cannot spend the same credits. If the AI provider reports more than we
   held, we pay the difference and the customer does not.
2. **Retries are safe.** A program that loses the connection can send the same request key again without paying
   twice. If we cannot confirm what a request used, the customer gets the credits back after 24 hours.
3. **No bill after the purchase.** The customer pays once. OpenAI and Cloudflare both say that a balance can go
   below zero and be collected later.
4. **Gifts have clear rules.** The buyer can replace a lost link, and a refund takes back only unused credits. The
   buyer never sees how the other person uses them.
5. **It is tested against failure.** Tests cover races, repeated payment notices, crashes and a backup restore.
   When the limiter or the database is down, the service refuses requests and does not guess.

All of this is tested with a simulated AI provider and simulated payments. See the
[runbook](TOKEN_API_PILOT_RUNBOOK.md) for the evidence.

## 7. Our weaknesses

| Weakness | Why it matters |
| --- | --- |
| Not on sale | No real payment, no real AI answer and no customer yet. The others work today. |
| Price | About five times the model price, for fewer features |
| The buyer cannot set the daily limit | This is our main selling point, but only our operator can change it. There is no limit for each key. The default daily limit is 10M credits, the whole pack, so it protects nobody by default. |
| One small text service | One model, at most 8,192 input and 1,024 output tokens, no streaming |
| Own API format | A buyer has to change code to try us and again to leave |
| One supplier | If OpenAI stops, we stop. OpenAI does not allow reselling access to its account, so we need its written answer first. OpenRouter forbids reselling its API, so it cannot be our backup. |
| Extra work on each request | We count tokens and write to the database before each call. The delay with a real provider is not measured. |
| Manual sign-up | Our operator creates each account. The pilot allows five orders. |
| Easy to copy | New API already has top-ups, online payment, codes and many models, and it is open source |
| No local advantage yet | FPT and GreenNode already offer local payment and models hosted in the region |

## 8. Why choose us

| Buyer | Best choice today | Could we win later? |
| --- | --- | --- |
| Developer who wants cheap tokens | OpenAI or Vercel | No |
| Team that wants many models | OpenRouter | No |
| Company in Vietnam that needs a VAT invoice or local hosting | FPT, or GreenNode for local hosting | Not without local payment and models |
| Teacher, club or agency that gives a fixed budget to other people | An OpenRouter key with a limit, or a NanoGPT invitation | **Yes**, if the giver can set the limits and the gift is simple |
| Company that wants to sell its own prepaid API | New API, LiteLLM or Stripe token billing | **Maybe**, with our limiter and ledger as software |

The honest sales message is: **"Give someone an AI budget that cannot be overspent."** The message "cheap tokens"
would be false.

## 9. What to change first

1. **Let the buyer set the limits.** Add a daily limit for each key, and let the buyer change it in the storefront.
   Without this, rivals have better budget control for most users, even though our limit is stricter.
2. **Give more credits for the same price.** With the cost assumptions of the business plan, 25M credits for $4.99
   still leaves about $1.55 per pack (31%), just above the 30% target. The buyer would pay two times the model price
   instead of five. This needs a new catalog version and no new code.
3. **Ask five possible buyers one question:** "Why would you not use an OpenRouter key with a daily limit?" If
   nobody has a good answer, stop selling tokens and offer the limiter and ledger as software.
4. **Accept the OpenAI request format, with streaming,** before opening sign-up to everyone. Buyers can then try us
   by changing one address.
5. **Get the written answer from OpenAI** before taking any real payment.

The 25M figure uses the plan's sample payment fee ($0.44) and $0.50 for support and other costs. Real costs may
differ.

## Sources

| Product | Pages |
| --- | --- |
| OpenAI | [Model price](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Prepaid billing](https://help.openai.com/en/articles/8264644-setting-up-and-managing-prepaid-api-billing) · [Spend limits](https://developers.openai.com/api/docs/guides/spend-limits) · [Services Agreement, 3.1](https://openai.com/policies/services-agreement/) · [Service Credit Terms](https://openai.com/policies/service-credit-terms/) |
| OpenRouter | [Fees and expiry](https://openrouter.ai/docs/faq) · [Pricing](https://openrouter.ai/pricing) · [Limits](https://openrouter.ai/docs/api-reference/limits) · [Cost of each request](https://openrouter.ai/docs/cookbook/administration/usage-accounting) · [Terms, 4 and 7](https://openrouter.ai/terms) · [Joining Stripe](https://openrouter.ai/blog/announcements/openrouter-is-joining-stripe/) |
| Vercel | [Pricing](https://vercel.com/docs/ai-gateway/pricing) · [Budgets](https://vercel.com/docs/ai-gateway/observability-and-spend/budgets) · [Questions](https://vercel.com/docs/ai-gateway/faq) |
| Cloudflare | [Unified Billing](https://developers.cloudflare.com/ai-gateway/features/unified-billing/) · [Spend limits](https://developers.cloudflare.com/ai-gateway/features/spend-limits/), which Cloudflare is replacing with Policies |
| Requesty | [Pricing](https://www.requesty.ai/pricing) |
| NanoGPT | [Pricing](https://nano-gpt.com/pricing) · [Key limits](https://docs.nano-gpt.com/api-reference/miscellaneous/rate-limits) · [Invitations](https://docs.nano-gpt.com/api-reference/endpoint/invitations-create) |
| FPT AI Factory | [Prices](https://factory.fpt.ai/pricing?service=serverless-inference) · [Starter plan](https://factory.fpt.ai/starter-plan-program) · [Billing](https://docs.fptcloud.com/docs/fpt-ai-factory/settings/billing/understanding-billing/) · [Top-up and VAT invoice](https://docs.fptcloud.com/docs/fpt-ai-factory/settings/billing/topping-up-your-wallet/) |
| GreenNode | [Models as a service](https://greennode.ai/product/model-as-a-service) · [Prices](https://greennode.ai/pricing) · [Payment](https://docs.greennode.ai/billing-management/experience-with-billing-and-payment/payment/online-payment) |
| LiteLLM | [Budget holds](https://docs.litellm.ai/docs/proxy/budget_reservation) · [Strict setting](https://docs.litellm.ai/docs/proxy/fail_closed_budgets) · [Reset periods](https://docs.litellm.ai/docs/proxy/budget_reset_and_tz) |
| New API | [Project](https://github.com/QuantumNous/new-api) · [Top-up and codes](https://docs.newapi.pro/en/docs/guide/feature-guide/user/topup) · [Hold code](https://github.com/QuantumNous/new-api/blob/main/service/billing_session.go) |
| Stripe | [Token billing](https://docs.stripe.com/billing/token-billing) |
