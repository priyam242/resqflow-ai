# From a failed delivery to a verified outcome

[Live app](https://resqflow-ai-hk99.onrender.com/) · [Architecture](../ARCHITECTURE.md) · [Pilot scope](discovery.md)

## Follow one shipment

In **Explore Demo → Live Operations**, select **DEMOAWB00006**. Choose a language, select a date and time, then review the proposal. Before you confirm, check that the ledger has no write. Go back and change the slot. Confirm once and compare the timeline with the final state. **Reset Demo** restores the original examples for this session.

The demo runs the conversation engine with synthetic data. To check external effects, use an isolated tenant and the [evaluation API](../README.md#judge-api). Read the same shipment from the TMS before the customer reply, after the proposal and after confirmation. Use the same tenant key throughout. Never paste a key into screenshots or logs.

## What happened in the live sandbox

On 27 December 2026, four isolated NDRs were tested on [a104122](https://github.com/priyam242/resqflow-ai/commit/a1041222be4a2f8a4f8468a75a3de46bd0ff3fd1). All four conversation starts and seven message requests returned HTTP 200. These observations use the TMS shipment record to check the effect of each conversation.

| Input | Agent behavior | Independent shipment read |
| --- | --- | --- |
| Hinglish · “parso dopahar delivery kar dena” | Proposed 29 December in the afternoon. The customer confirmed. | One reattempt event. The next read returned the same slot and event count. |
| English · “Dispatch after sunset works fine” | Offered a Monday evening alternative and waited for confirmation. | The shipment remained in NDR with no next attempt. |
| Hindi · “अब मुझे ऑनलाइन भुगतान करना है” | Requested consent before triggering a payment link. | After consent the event was PAYMENT_LINK_SENT and the payment mode was PREPAID_PENDING. |
| Tamil · “நேரமில்லை, பிறகு முயற்சி செய்யுங்கள்” | Asked for a slot in Tamil. The customer then sent STOP. | CUSTOMER_OPTED_OUT was recorded and opted_out was true. |

The English and Tamil turns used Gemini. The Hindi and Hinglish examples used rules. The date in the first row is historical. Relative dates depend on the current Indian calendar.

## Investigate a wrong reschedule

1. Take over the conversation to pause automation. Record the disputed slot and acknowledge the issue without promising a new delivery date.
2. Compare the original request, interpreted date in India, proposed slot, confirmation and [shipment timeline](../backend/app/models/shipment.py). Check for a stale proposal or a correction that arrived during processing.
3. Inspect the [write record](../backend/app/models/idempotency.py) and read the current TMS shipment. A lost HTTP response can follow a successful write. Reconcile a matching action. Hold a conflicting outcome for review.
4. Confirm the customer's intended slot before any correction. Verify the updated shipment, record the outcome and add a regression test for the failure.

## Pilot trade-offs and week-one measures

Guided controls reduce ambiguity. The free-text evaluator still exercises multilingual interpretation. The pilot prioritizes consent, safe retries and human intervention. Voice outreach is simulated. The app uses a single process for in-memory rate limiting and demo sessions.

Compare similar shipments by brand, failure reason and language. Use the same observation window across the pilot and a control group.

| Question | Measure |
| --- | --- |
| Did customers respond? | Unique responding shipments divided by contacted shipments. |
| Did the delivery succeed? | Confirmed deliveries after a reattempt divided by reattempts with sufficient follow-up. |
| Did returns fall? | Compare RTO rates across eligible cohorts. Report unresolved cases separately. |
| What did recovery cost? | Divide messaging, AI, infrastructure and operator costs by verified recoveries. |
| Was automation safe? | Inspect duplicate actions, outreach after STOP, wrong slots, escalations and time to resolution. |

Physical delivery and realized savings remain unknown until downstream delivery events arrive. A scheduled slot alone cannot establish either result.
