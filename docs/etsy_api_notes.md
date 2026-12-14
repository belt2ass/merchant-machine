# Etsy Open API v3: verified facts (checked 2026-12-14)

Source: Etsy's official OpenAPI spec (`https://www.etsy.com/openapi/generated/oas/3.0.0.json`)
and developers.etsy.com (authentication + rate-limit pages). Re-check when anything fails.

| Fact | Value | Source |
|---|---|---|
| Base URL | `https://openapi.etsy.com` | spec `servers` |
| API key header | `x-api-key: <keystring>:<shared_secret>` (both, colon-joined) | spec + auth page |
| User auth | `Authorization: Bearer <access_token>` (token is prefixed `<user_id>.`) | auth page |
| Authorize URL | `https://www.etsy.com/oauth/connect` | spec |
| Token URL | spec: `https://openapi.etsy.com/v3/public/oauth/token`; auth page: `https://api.etsy.com/v3/public/oauth/token` | **two sources disagree**: we use the spec's; configurable |
| PKCE | required, `code_challenge_method=S256` | auth page |
| redirect_uri | must start with `https://`; must be registered on the app | auth page |
| Token lifetimes | access 3600 s; refresh 90 days | auth page |
| Scopes we use | `listings_r listings_w shops_r transactions_r` | spec |
| Create listing | `POST /v3/application/shops/{shop_id}/listings` (form-urlencoded) → draft | spec `createDraftListing` |
| Required fields | quantity, title, description, price, who_made, when_made, taxonomy_id | spec |
| `who_made` | `i_did` \| `someone_else` \| `collective` (needs is_supply + when_made) | spec |
| `when_made` | `made_to_order`, `2020_2026`, … | spec |
| `type` | `physical` \| `download` \| `both` | spec |
| Image upload | `POST …/listings/{listing_id}/images` multipart, field `image`; optional rank, alt_text (≤500) | spec |
| File upload | `POST …/listings/{listing_id}/files` multipart, fields `file` + `name`; optional rank | spec |
| Publish | `PATCH …/listings/{listing_id}` with `state=active`; needs ≥1 image | spec |
| Personalization | `POST …/listings/{listing_id}/personalization` JSON `personalization_questions`; one `text_input` question supported; question_text 1–45 chars | spec |
| Orders | `GET /v3/application/shops/{shop_id}/receipts` filters min_created, was_paid, was_shipped…; transactions[].variations[].formatted_name / formatted_value hold personalization | spec |
| Title chars | letters, numbers, punctuation, math symbols, spaces, ™©®; `% : & +` once each | spec |
| Tag chars | letters, numbers, spaces, `- '` ™©® | spec |
| Rate limits | per-key QPS + QPD (sliding 24 h); headers x-limit-per-second, x-remaining-this-second, x-limit-per-day, x-remaining-today; 429 + `retry-after` | rate-limits page |
| Taxonomy | `GET /v3/application/seller-taxonomy/nodes` (api key only) | spec |

| Market search | `GET /v3/application/listings/active?keywords=` (api key only) → `count` + listings (price Money {amount, divisor}, num_favorers, is_personalizable, tags, original_creation_timestamp) | spec |
| Reviews | `GET /v3/application/listings/{id}/reviews` → rating, review text (no reviewer identity) | spec |
| Batch listings | `GET /v3/application/listings/batch?listing_ids=1&listing_ids=2` (OpenAPI default array style) | spec |
| **No views** | ShopListing has no views field: our views come from your Etsy Stats | spec |

## NOT verified (enforced conservatively or needs you)

- Title ≤ 140 chars, ≤ 13 tags, tag ≤ 20 chars: Etsy listing-editor limits, not in the API spec.
  We enforce them; the API would reject if they were stricter.
- File size limits for digital files: not in the spec. We keep PDFs under 20 MB.
- **AI / "made by" disclosure wording**: etsy.com/legal/creativity blocks automated readers.
  `config/listing.yaml` → `disclosure` must be read and confirmed by you (`disclosure_confirmed: true`)
  before anything publishes.
- **Etsy API Terms of Use** (etsy.com/legal/api) blocks automated readers. Market research
  (`mm research`) stays off until you read them and set `sources.etsy_api.enabled` + `tos_confirmed`.
- Max ids per batch call: we send 100 at a time.
- Whether a `download` listing needs a shipping/processing profile: unknown; the API error will say.
