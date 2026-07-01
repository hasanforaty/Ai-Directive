# Hotel RAG Fixture

This fixture is a fictional customer-service corpus for testing AI Directive
Knowledge/RAG and the planned embeddable customer chat widget.

## Files

- `aurora_hotel_guest_guide.md` — ready-to-ingest hotel policy and guest-service
  guide.
- `aurora_hotel_eval.jsonl` — evaluation prompts with expected answers and
  required supporting facts.

## Suggested Ingestion

In the app:

1. Open **Knowledge**.
2. Upload or paste `aurora_hotel_guest_guide.md`.
3. Add tags: `hotel-demo`, `aurora-harbor`, `customer-support`.
4. Use the retrieval test box with tag filter `hotel-demo`.

For the future embed-chat test, create a Connection Control route with Knowledge
enabled and `doc_tags=["hotel-demo"]`, then bind the public embed key to that
route.

## What This Tests

- Exact facts: prices, times, distances, fees, policy thresholds.
- Multi-clause answers: shuttle schedule plus cost plus reservation deadline.
- Negative control: questions not answered by the corpus, such as spa hours.
- Tag-scoped retrieval: the route should answer only from `hotel-demo` docs.
- Customer phrasing: questions are written like website visitors, not like
  document headings.

## Recommended Pass Criteria

- The answer includes all `required_facts`.
- The answer does not invent facts not present in the corpus.
- For `negative-control`, the answer clearly says the information is not in the
  provided documents.
- The UI shows the hotel guide as a cited source.
- The same result works through normal Chat and the planned embedded widget.

## Source Inspiration

The corpus is synthetic. It was shaped from common public hotel FAQ categories
such as check-in/checkout, cancellation, parking, pets, accessibility,
breakfast, luggage, smoking, and local transportation. Do not treat it as a real
hotel policy.

Reference surfaces used for category selection:

- Hilton Help Center: https://www.hilton.com/en/help-center/
- Hilton pet-friendly overview: https://www.hilton.com/en/pet-friendly/
- Hyatt FAQ/additional questions: https://www.hyatt.com/help/faqs/additional-questions
- Hyatt hotel policy examples: https://www.hyatt.com/hyatt-place/en-US/abqzu-hyatt-place-albuquerque-uptown/policies
- Marriott reservation change/cancel help: https://help.marriott.com/s/article/change-cancel-marriott-reservation
