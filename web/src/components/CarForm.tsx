import { useId, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { fuelLabel } from "../lib/car";
import { COLORS, FIELD_ORDER, validate } from "../lib/form";
import type { FormState } from "../lib/form";
import { formatPercent, groupDigits } from "../lib/format";
import type { Meta } from "../types";

const MAIN_FUELS = ["Petrol", "Diesel", "Hybrid", "CNG"];
const SHORT: Record<string, string> = { Automatic: "Auto" };

interface FieldProps {
  name: string;
  label: string;
  hint?: string;
  error?: string;
  optional?: boolean;
  full?: boolean;
  children: (ids: { id: string; describedBy: string | undefined }) => ReactNode;
}

function Field({ name, label, hint, error, optional, full, children }: FieldProps) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={`field${full ? " full" : ""}`} data-field={name}>
      <label htmlFor={id}>
        {label}
        {optional && <span className="optional"> (optional)</span>}
      </label>
      {children({ id, describedBy })}
      {hint && (
        <p className="hint" id={hintId}>
          {hint}
        </p>
      )}
      {error && (
        <p className="error" id={errorId} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

interface SegmentedProps {
  name: string;
  label: string;
  options: string[];
  value: string;
  display?: (option: string) => string;
  onChange: (value: string) => void;
  error?: string;
  /** extra control rendered as the last segment (used for the less common fuel types) */
  extra?: ReactNode;
}

function Segmented({ name, label, options, value, display = (o) => o, onChange, error, extra }: SegmentedProps) {
  const id = useId();
  return (
    <div className="field" data-field={name}>
      <span className="label" id={`${id}-label`}>
        {label}
      </span>
      <div className="segmented" role="group" aria-labelledby={`${id}-label`}>
        {options.map((option) => (
          <button key={option} type="button" aria-pressed={value === option} onClick={() => onChange(option)}>
            {display(option)}
          </button>
        ))}
        {extra}
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

interface Props {
  meta: Meta;
  form: FormState;
  onChange: (update: (current: FormState) => FormState) => void;
  busy: boolean;
  /** messages from a 422 response, keyed by field */
  serverErrors?: Record<string, string>;
  onSubmit: (form: FormState) => void;
}

export function CarForm({ meta, form, onChange, busy, serverErrors = {}, onSubmit }: Props) {
  const [clientErrors, setClientErrors] = useState<Record<string, string>>({});
  const root = useRef<HTMLFormElement>(null);
  const errors = { ...serverErrors, ...clientErrors };

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    onChange((current) => ({ ...current, [key]: value }));
    setClientErrors((current) => {
      if (!(key in current)) return current;
      const { [key as string]: _removed, ...rest } = current;
      return rest;
    });
  };

  const knownMake = meta.makes.find((m) => m.toLowerCase() === form.make.trim().toLowerCase());
  const modelOptions = knownMake ? (meta.models_by_make[knownMake] ?? []) : [];
  const otherFuels = meta.fuel_types.filter((f) => !MAIN_FUELS.includes(f));
  const fuelIsOther = otherFuels.includes(form.fuel_type);
  const info = meta.model_info;

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const found = validate(form, meta);
    setClientErrors(found);
    const first = FIELD_ORDER.find((name) => name in found);
    if (first) {
      root.current
        ?.querySelector<HTMLElement>(`[data-field="${first}"] input, [data-field="${first}"] select, [data-field="${first}"] button`)
        ?.focus();
      return;
    }
    onSubmit(form);
  }

  return (
    <form ref={root} onSubmit={handleSubmit} noValidate aria-label="Car details">
      <fieldset disabled={busy} className="bare">
        <legend className="visually-hidden">Car details</legend>

        <div className="form-grid">
          <Field name="make" label="Make" error={errors.make}>
            {({ id, describedBy }) => (
              <>
                <input
                  id={id}
                  className="control"
                  list={`${id}-makes`}
                  value={form.make}
                  onChange={(e) => set("make", e.target.value)}
                  placeholder="Toyota"
                  autoComplete="off"
                  aria-invalid={!!errors.make}
                  aria-describedby={describedBy}
                />
                <datalist id={`${id}-makes`}>
                  {meta.makes.map((m) => (
                    <option key={m} value={m} />
                  ))}
                </datalist>
              </>
            )}
          </Field>
          <Field name="model_name" label="Model" error={errors.model_name}>
            {({ id, describedBy }) => (
              <>
                <input
                  id={id}
                  className="control"
                  list={`${id}-models`}
                  value={form.model_name}
                  onChange={(e) => set("model_name", e.target.value)}
                  placeholder="Corolla"
                  autoComplete="off"
                  aria-invalid={!!errors.model_name}
                  aria-describedby={describedBy}
                />
                <datalist id={`${id}-models`}>
                  {modelOptions.map((m) => (
                    <option key={m} value={m} />
                  ))}
                </datalist>
              </>
            )}
          </Field>

          <Field
            name="variant"
            label="Variant"
            optional
            full
            hint="Trim and engine as in the listing title, e.g. “Altis Grande 1.8”. It makes the estimate noticeably better."
            error={errors.variant}
          >
            {({ id, describedBy }) => (
              <input
                id={id}
                className="control"
                value={form.variant}
                onChange={(e) => set("variant", e.target.value)}
                autoComplete="off"
                aria-describedby={describedBy}
              />
            )}
          </Field>

          <Field name="model_year" label="Model year" error={errors.model_year}>
            {({ id, describedBy }) => (
              <input
                id={id}
                className="control"
                inputMode="numeric"
                value={form.model_year}
                onChange={(e) => set("model_year", e.target.value)}
                placeholder="2019"
                aria-invalid={!!errors.model_year}
                aria-describedby={describedBy}
              />
            )}
          </Field>
          <Field name="mileage" label="Mileage (km)" error={errors.mileage}>
            {({ id, describedBy }) => (
              <input
                id={id}
                className="control"
                inputMode="numeric"
                value={form.mileage}
                onChange={(e) => set("mileage", e.target.value)}
                placeholder={groupDigits(68000)}
                aria-invalid={!!errors.mileage}
                aria-describedby={describedBy}
              />
            )}
          </Field>

          <Field name="city" label="City" error={errors.city}>
            {({ id, describedBy }) => (
              <>
                <input
                  id={id}
                  className="control"
                  list={`${id}-cities`}
                  value={form.city}
                  onChange={(e) => set("city", e.target.value)}
                  placeholder="Lahore"
                  autoComplete="off"
                  aria-invalid={!!errors.city}
                  aria-describedby={describedBy}
                />
                <datalist id={`${id}-cities`}>
                  {meta.cities.map((c) => (
                    <option key={c} value={c} />
                  ))}
                </datalist>
              </>
            )}
          </Field>
          <Field name="registered_in" label="Registered in" error={errors.registered_in}>
            {({ id, describedBy }) => (
              <>
                <input
                  id={id}
                  className="control"
                  list={`${id}-registered`}
                  value={form.unregistered ? "" : form.registered_in}
                  disabled={form.unregistered}
                  onChange={(e) => set("registered_in", e.target.value)}
                  placeholder={form.unregistered ? "Not registered" : "Lahore"}
                  autoComplete="off"
                  aria-invalid={!!errors.registered_in}
                  aria-describedby={describedBy}
                />
                <datalist id={`${id}-registered`}>
                  {meta.registered_in.map((r) => (
                    <option key={r} value={r} />
                  ))}
                </datalist>
                <label className="hint check">
                  <input
                    type="checkbox"
                    checked={form.unregistered}
                    onChange={(e) => set("unregistered", e.target.checked)}
                  />
                  Not registered
                </label>
              </>
            )}
          </Field>

          <Field
            name="engine_capacity"
            label="Engine capacity (cc)"
            optional
            hint="Leave empty for electric cars or if you are not sure."
            error={errors.engine_capacity}
          >
            {({ id, describedBy }) => (
              <input
                id={id}
                className="control"
                inputMode="numeric"
                value={form.engine_capacity}
                onChange={(e) => set("engine_capacity", e.target.value)}
                placeholder="1600"
                aria-invalid={!!errors.engine_capacity}
                aria-describedby={describedBy}
              />
            )}
          </Field>
          <Field name="color" label="Color" optional error={errors.color}>
            {({ id, describedBy }) => (
              <select
                id={id}
                className="control"
                value={form.color}
                onChange={(e) => set("color", e.target.value)}
                aria-describedby={describedBy}
              >
                <option value="">Not given</option>
                {COLORS.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            )}
          </Field>
        </div>

        <div className="segments-row">
          <Segmented
            name="fuel_type"
            label="Engine type"
            options={MAIN_FUELS.filter((f) => (meta.fuel_types as string[]).includes(f))}
            value={form.fuel_type}
            onChange={(v) => set("fuel_type", v as FormState["fuel_type"])}
            extra={
              otherFuels.length > 0 && (
                <select
                  className={`other-fuel${fuelIsOther ? " selected" : ""}`}
                  aria-label="Other engine type"
                  value={fuelIsOther ? form.fuel_type : ""}
                  onChange={(e) => set("fuel_type", e.target.value as FormState["fuel_type"])}
                >
                  <option value="" disabled>
                    Other…
                  </option>
                  {otherFuels.map((f) => (
                    <option key={f} value={f}>
                      {fuelLabel(f)}
                    </option>
                  ))}
                </select>
              )
            }
          />
          <Segmented
            name="transmission"
            label="Transmission"
            options={meta.transmissions}
            value={form.transmission}
            display={(o) => SHORT[o] ?? o}
            onChange={(v) => set("transmission", v as FormState["transmission"])}
            error={errors.transmission}
          />
          <Segmented
            name="assembly"
            label="Assembly"
            options={meta.assemblies}
            value={form.assembly}
            onChange={(v) => set("assembly", v as FormState["assembly"])}
            error={errors.assembly}
          />
        </div>

        <div className="form-footer">
          <p className="mono-note">
            {info?.typical_error != null && info.trained_on_listings != null
              ? `typical error ${formatPercent(info.typical_error)} · learned from ${groupDigits(info.trained_on_listings)} listings`
              : "an estimate in about a second"}
          </p>
          <button type="submit" className="btn btn-primary btn-large" disabled={busy}>
            {busy ? "Estimating…" : "Estimate price"}
          </button>
        </div>
      </fieldset>
    </form>
  );
}
