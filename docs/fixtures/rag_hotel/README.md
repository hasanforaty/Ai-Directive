# Hotel RAG Fixture

This fixture is a fictional customer-service corpus for testing AI Directive
Knowledge/RAG and the embeddable customer chat widget.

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

## Embedded Chat Test

1. Open **Settings -> API gateway**.
2. Create a Chat route that uses a free/local test model.
3. Enable **Documents** and set document tags to `hotel-demo`.
4. Open **Settings -> Embed chats**.
5. Create a widget bound to that route.
6. Add allowed origin `http://localhost:5173` for local app testing, or the
   origin of the page where you will paste the snippet.
7. Copy the generated snippet into a simple HTML page and open it in a browser.
8. Ask questions from `aurora_hotel_eval.jsonl`.

Expected behavior:

- Answers should cite the hotel guide source chip.
- The negative-control prompt should say the information is not in the provided
  documents instead of inventing a policy.
- Settings -> API gateway should show a recent event for the widget call with
  safe usage/source metadata and no prompt body.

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
- The same result works through normal Chat and the embedded widget.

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
