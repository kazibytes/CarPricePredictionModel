import { useId, useState } from "react";
import type { FormEvent } from "react";
import { ApiError } from "../api";
import type { Api } from "../api";
import { formatPkr, parsePrice } from "../lib/format";
import type { LabelType } from "../types";

const MIN_PRICE = 100_000;
const MAX_PRICE = 500_000_000;

const CHOICES: { value: LabelType; label: string }[] = [
  { value: "sale_confirmed", label: "It sold for" },
  { value: "user_estimate", label: "I think it is worth" },
  { value: "listing_ask", label: "I am listing it at" },
];

interface Props {
  api: Api;
  requestId: string;
  clientId: string;
}

type Status = { kind: "idle" } | { kind: "sending" } | { kind: "done" } | { kind: "error"; message: string };

export function FeedbackForm({ api, requestId, clientId }: Props) {
  const id = useId();
  const [label, setLabel] = useState<LabelType>("user_estimate");
  const [price, setPrice] = useState("");
  const [notes, setNotes] = useState("");
  const [fieldError, setFieldError] = useState<string>();
  const [status, setStatus] = useState<Status>({ kind: "idle" });

  const parsed = parsePrice(price);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (parsed === null || parsed < MIN_PRICE || parsed > MAX_PRICE) {
      setFieldError(
        `Enter a price between ${formatPkr(MIN_PRICE)} and ${formatPkr(MAX_PRICE)}, e.g. 28 lakh or 2800000.`,
      );
      return;
    }
    setFieldError(undefined);
    setStatus({ kind: "sending" });
    try {
      await api.sendFeedback({
        request_id: requestId,
        label_type: label,
        price_pkr: parsed,
        ...(notes.trim() ? { notes: notes.trim() } : {}),
        client_id: clientId,
      });
      setStatus({ kind: "done" });
    } catch (error) {
      const message =
        error instanceof ApiError && error.kind === "conflict"
          ? "You have already sent feedback for this estimate. Thank you!"
          : error instanceof ApiError && error.kind === "not_found"
            ? "We could not find this estimate any more. Please get a new estimate and try again."
            : error instanceof ApiError
              ? error.message
              : "Something went wrong. Please try again.";
      setStatus({ kind: "error", message });
    }
  }

  if (status.kind === "done") {
    return (
      <section className="feedback" aria-live="polite">
        <h2 className="section-title">Thank you!</h2>
        <p>Your price helps us check and improve the estimates.</p>
      </section>
    );
  }

  return (
    <section className="feedback" aria-labelledby={`${id}-title`}>
      <h2 className="section-title" id={`${id}-title`}>
        Help improve this tool
      </h2>
      <p className="hint">Do you know what this car is really worth? Tell us — it takes ten seconds.</p>
      <form onSubmit={submit} noValidate>
        <fieldset disabled={status.kind === "sending"}>
          <legend className="visually-hidden">Your price</legend>
          <div className="segmented" role="radiogroup" aria-label="What kind of price is it?">
            {CHOICES.map((choice) => (
              <label key={choice.value} className={label === choice.value ? "selected" : undefined}>
                <input
                  type="radio"
                  name={`${id}-label`}
                  value={choice.value}
                  checked={label === choice.value}
                  onChange={() => setLabel(choice.value)}
                />
                {choice.label}
              </label>
            ))}
          </div>

          <div className="field">
            <label htmlFor={`${id}-price`}>Price (PKR)</label>
            <input
              id={`${id}-price`}
              className="control"
              value={price}
              onChange={(e) => {
                setPrice(e.target.value);
                setFieldError(undefined);
              }}
              placeholder="28 lakh or 2800000"
              inputMode="decimal"
              autoComplete="off"
              aria-invalid={!!fieldError}
              aria-describedby={`${id}-price-help`}
            />
            <p className="hint" id={`${id}-price-help`}>
              {parsed !== null ? `= ${formatPkr(parsed)}` : "You can type lakh or crore, e.g. “28 lakh”."}
            </p>
            {fieldError && (
              <p className="error" role="alert">
                {fieldError}
              </p>
            )}
          </div>

          <div className="field">
            <label htmlFor={`${id}-notes`}>
              Anything else? <span className="optional">(optional)</span>
            </label>
            <textarea
              id={`${id}-notes`}
              className="control"
              value={notes}
              maxLength={500}
              rows={2}
              onChange={(e) => setNotes(e.target.value)}
              aria-describedby={`${id}-notes-help`}
            />
            <p className="hint" id={`${id}-notes-help`}>
              Please do not include names, phone numbers or number plates.
            </p>
          </div>

          {status.kind === "error" && (
            <p className="error" role="alert">
              {status.message}
            </p>
          )}
          <button type="submit" className="btn">
            {status.kind === "sending" ? "Sending…" : "Send feedback"}
          </button>
        </fieldset>
      </form>
    </section>
  );
}
