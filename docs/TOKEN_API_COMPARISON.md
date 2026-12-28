# Our token API compared with other sellers

This chapter compares our [prepaid token API](TOKEN_API_BUSINESS_PLAN.md) with products already on the market.
Prices and features come from the sellers' own pages, read on December 28, 2026. We did not buy or test the
other products. "Not stated" means the pages we read do not say. The [sources](#sources) are at the end.

## 1. The short answer

- **We cannot win on price.** At $4.99 for 10M credits, a buyer pays about five times OpenAI's own price for the
  same model. In Vietnam we cost about ten times as much as a local API shop.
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
| API shops in Vietnam | APIZ, RevidAPI, Chợ Tài Khoản | Many models through a shop's own server, paid in đồng, far below the makers' prices |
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

### Prices in Vietnam

The same 5,000 requests in đồng, at 26,000đ for one dollar:

| Seller | Model | Cost |
| --- | --- | ---: |
| **Our pack** | GPT-6 Luna | **130,000đ** |
| RevidAPI | GPT-6 Luna | 66,000đ |
| GreenNode | GLM-5.3 Flash | 35,000đ |
| OpenAI | GPT-6 Luna | 26,000đ |
| APIZ | GPT-6 Luna | 13,200đ |
| Chợ Tài Khoản, 19,000đ plan for 1 day | GPT-5.6 Luna | 4,300đ |
| Chợ Tài Khoản, 449,000đ plan for 30 days | DeepSeek V4.1 Flash | 200đ |

On that last plan, 10M input tokens of DeepSeek V4.1 Flash cost about 225đ, or **$0.01**. Three details matter when
reading such a price:

- **The plan counts quota, not tokens.** One DeepSeek V4.1 Flash input token uses 0.1 of a unit. One Claude Opus 5.5
  output token uses 47.88 units, so "10M tokens" can be about 200,000 real ones.
- **The price needs the whole plan.** It holds only for a buyer who uses 2 billion units in 30 days. The rest is lost
  when the plan ends. APIZ sells by use, and money added there does not expire.
- **The shops sell below the maker's price.** APIZ asks about half of OpenAI's price for GPT-6 Luna. We cannot do that
  while we pay OpenAI's normal price: at $0.01 we would lose $0.99 on each fully used pack. The pages do not explain
  where the low price comes from. APIZ says that it is not a partner or agent of the model makers.

Buyers cannot easily check which model answers. A 2026 study of three such services, not these shops, found that
45.83% of its model identity tests failed. This does not show that the Vietnamese shops do the same.

## 4. Budget control

| Product | Limits a buyer can set | What happens at the limit |
| --- | --- | --- |
| OpenAI | Month, for the organization, project or key | "Enforcement is not instantaneous". The prepaid balance can also go below zero. |
| OpenRouter | Day, week or month, for a key or member | Refused. The docs do not say how exact a key limit is when many requests run at once. |
| Vercel | Day, week, month or total, for the team, project, key or user | "The request that crosses the limit can still finish" |
| Cloudflare | A time window, for the gateway, model or user label | "Spend limits are eventually consistent", so a burst can pass the limit |
| NanoGPT | Day, week and month, for each key | "Concurrent requests can go slightly over a limit" |
| LiteLLM | Day, week, month and more, for keys, users and teams | Can go a little over by default. A strict setting refuses the request first. |
| APIZ | A limit for each key | Not stated |
| New API | Total for a key, and daily, weekly or monthly for subscriptions | Holds the cost first, but skips the hold for accounts with a large balance |
| **Ours** | Day, for the whole workspace. The buyer can lower it. | Refused before the AI call. The pack and the day are checked together. |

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
| Local payment in Vietnam | None | VNPAY at FPT, with a VAT invoice. MoMo, ZaloPay and bank transfer at GreenNode. VietQR at APIZ, from 26,000đ. |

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
| Price | About five times the model price, for fewer features. About ten times APIZ for the same model in Vietnam. |
| One daily limit for the whole workspace | This is our main selling point. The buyer can now lower it in the storefront, but there is no limit for each key. The default is 10M credits, the whole pack, so it protects nobody until the buyer changes it. |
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
| Developer in Vietnam who wants the lowest price | A local API shop, with its risks | No, not while we pay the maker's normal price |
| Team that wants many models | OpenRouter | No |
| Company in Vietnam that needs a VAT invoice or local hosting | FPT, or GreenNode for local hosting | Not without local payment and models |
| Teacher, club or agency that gives a fixed budget to other people | An OpenRouter key with a limit, or a NanoGPT invitation | **Yes**, if the giver can set the limits and the gift is simple |
| Company that wants to sell its own prepaid API | New API, LiteLLM or Stripe token billing | **Maybe**, with our limiter and ledger as software |

The honest sales message is: **"Give someone an AI budget that cannot be overspent."** The message "cheap tokens"
would be false.

## 9. What to change first

1. **Add a daily limit for each key.** The buyer can already lower the limit of the whole workspace in the storefront.
   Without a limit for each key, rivals have better budget control for most users, even though our limit is stricter.
2. **Lower the price.** With the cost assumptions of the business plan, 25M credits for $4.99
   still leaves about $1.55 per pack (31%), just above the 30% target. The buyer would pay two times the model price
   instead of five.
   For Vietnam, sell in đồng by bank transfer, because the $0.30 card fee makes small packs expensive. The payment
   service payOS says that its gateway is free. A 10M pack costs us 26,000đ, so a price of **39,000đ** leaves 13,000đ
   (33%) before support and tax. OpenAI's slower Flex service costs half, so **19,000đ** would leave 6,000đ (32%). The
   price needs only a new catalog version. Payment by bank transfer and Flex need new code.
3. **Ask five possible buyers one question:** "Why would you not use an OpenRouter key with a daily limit?" If
   nobody has a good answer, stop selling tokens and offer the limiter and ledger as software.
4. **Accept the OpenAI request format, with streaming,** before opening sign-up to everyone. Buyers can then try us
   by changing one address.
5. **Get the written answer from OpenAI** before taking any real payment.

Even at 39,000đ or 19,000đ we stay above APIZ, so the price alone will not bring buyers in Vietnam. The 25M figure uses the plan's sample payment fee ($0.44) and $0.50 for support and other costs. Real costs may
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
| Shops in Vietnam | [APIZ prices](https://apiz.vn/api-gia-re/) · [APIZ top-up](https://api.apiz.vn/) · [RevidAPI prices](https://revidapi.com/articles/bang-gia-api-ai-vi) · [Chợ Tài Khoản plans and quota rates](https://api.chotaikhoan.com/) |
| Study of resold APIs | [Real Money, Fake Models](https://arxiv.org/abs/2603.01919) |
| Payment in Vietnam | [payOS](https://payos.vn/) |
| LiteLLM | [Budget holds](https://docs.litellm.ai/docs/proxy/budget_reservation) · [Strict setting](https://docs.litellm.ai/docs/proxy/fail_closed_budgets) · [Reset periods](https://docs.litellm.ai/docs/proxy/budget_reset_and_tz) |
| New API | [Project](https://github.com/QuantumNous/new-api) · [Top-up and codes](https://docs.newapi.pro/en/docs/guide/feature-guide/user/topup) · [Hold code](https://github.com/QuantumNous/new-api/blob/main/service/billing_session.go) |
| Stripe | [Token billing](https://docs.stripe.com/billing/token-billing) |
