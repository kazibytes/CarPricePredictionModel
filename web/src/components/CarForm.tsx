import { useId, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import type { Assembly, FuelType, Meta, PredictRequest, Transmission } from "../types";

export interface FormState {
  make: string;
  model_name: string;
  variant: string;
  model_year: string;
  mileage: string;
  engine_capacity: string;
  fuel_type: FuelType;
  transmission: Transmission | "";
  assembly: Assembly | "";
  city: string;
  unregistered: boolean;
  registered_in: string;
  color: string;
}

export const EMPTY_FORM: FormState = {
  make: "",
  model_name: "",
  variant: "",
  model_year: "",
  mileage: "",
  engine_capacity: "",
  fuel_type: "Petrol",
  transmission: "",
  assembly: "",
  city: "",
  unregistered: false,
  registered_in: "",
  color: "",
};

// Values the server understands (it groups free-text colours); empty means "not given".
const COLORS = ["White", "Silver", "Black", "Grey", "Blue", "Red", "Green", "Beige", "Other"];

const FIELD_ORDER = [
  "make",
  "model_name",
  "variant",
  "model_year",
  "mileage",
  "engine_capacity",
  "fuel_type",
  "transmission",
  "assembly",
  "city",
  "registered_in",
  "color",
];

function toInt(text: string): number | null {
  const cleaned = text.replace(/[,\s]/g, "");
  return /^\d+$/.test(cleaned) ? Number(cleaned) : null;
}

export function validate(form: FormState, meta: Meta): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!form.make.trim()) errors.make = "Enter the make, e.g. Toyota.";
  if (!form.model_name.trim()) errors.model_name = "Enter the model, e.g. Corolla.";

  const [minYear, maxYear] = meta.model_year_range;
  const year = toInt(form.model_year);
  if (year === null || year < minYear || year > maxYear) {
    errors.model_year = `Enter a model year between ${minYear} and ${maxYear}.`;
  }

  const mileage = toInt(form.mileage);
  if (mileage === null || mileage > meta.mileage_max_km) {
    errors.mileage = `Enter the mileage in km (0 to ${meta.mileage_max_km.toLocaleString("en-US")}).`;
  }

  if (form.engine_capacity.trim()) {
    const [minCc, maxCc] = meta.engine_capacity_range_cc;
    const cc = toInt(form.engine_capacity);
    if (cc === null || cc < minCc || cc > maxCc) {
      errors.engine_capacity = `Engine size in cc must be ${minCc} to ${maxCc}, or leave it empty.`;
    }
  }

  if (!form.transmission) errors.transmission = "Choose the transmission.";
  if (!form.assembly) errors.assembly = "Choose local or imported.";
  if (!form.city.trim()) errors.city = "Enter the city the car is in.";
  if (!form.unregistered && !form.registered_in.trim()) {
    errors.registered_in = "Enter where it is registered, or tick “Not registered”.";
  }
  return errors;
}

/** Only fields the user actually filled in are sent. Call after validate() passed. */
export function buildRequest(form: FormState, clientId: string): PredictRequest {
  const request: PredictRequest = {
    make: form.make.trim(),
    model_name: form.model_name.trim(),
    model_year: toInt(form.model_year) as number,
    mileage: toInt(form.mileage) as number,
    fuel_type: form.fuel_type,
    transmission: form.transmission as Transmission,
    assembly: form.assembly as Assembly,
    city: form.city.trim(),
    client_id: clientId,
  };
  if (form.variant.trim()) request.variant = form.variant.trim();
  if (form.engine_capacity.trim()) request.engine_capacity = toInt(form.engine_capacity) as number;
  if (!form.unregistered && form.registered_in.trim()) request.registered_in = form.registered_in.trim();
  if (form.color) request.color = form.color;
  return request;
}

interface FieldProps {
  name: string;
  label: string;
  hint?: string;
  error?: string;
  optional?: boolean;
  children: (ids: { id: string; describedBy: string | undefined }) => ReactNode;
}

function Field({ name, label, hint, error, optional, children }: FieldProps) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={`field${error ? " has-error" : ""}`} data-field={name}>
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

interface Props {
  meta: Meta;
  busy: boolean;
  /** messages from a 422 response, keyed by field */
  serverErrors?: Record<string, string>;
  onSubmit: (form: FormState) => void;
}

export function CarForm({ meta, busy, serverErrors = {}, onSubmit }: Props) {
  const [form, setForm] = useState<FormState>(EMPTY_FORM);
  const [clientErrors, setClientErrors] = useState<Record<string, string>>({});
  const root = useRef<HTMLFormElement>(null);
  const errors = { ...serverErrors, ...clientErrors };

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((current) => ({ ...current, [key]: value }));
    setClientErrors((current) => {
      if (!(key in current)) return current;
      const { [key as string]: _removed, ...rest } = current;
      return rest;
    });
  };

  const knownMake = meta.makes.find((m) => m.toLowerCase() === form.make.trim().toLowerCase());
  const modelOptions = knownMake ? (meta.models_by_make[knownMake] ?? []) : [];

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const found = validate(form, meta);
    setClientErrors(found);
    const first = FIELD_ORDER.find((name) => name in found);
    if (first) {
      root.current
        ?.querySelector<HTMLElement>(`[data-field="${first}"] input, [data-field="${first}"] select`)
        ?.focus();
      return;
    }
    onSubmit(form);
  }

  return (
    <form ref={root} onSubmit={handleSubmit} noValidate aria-label="Car details">
      <fieldset disabled={busy}>
        <legend className="visually-hidden">Car details</legend>

        <div className="row">
          <Field name="make" label="Make" error={errors.make}>
            {({ id, describedBy }) => (
              <>
                <input
                  id={id}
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
        </div>

        <Field
          name="variant"
          label="Variant"
          optional
          hint="Trim and engine as in the listing title, e.g. “Altis Grande 1.8”."
          error={errors.variant}
        >
          {({ id, describedBy }) => (
            <input
              id={id}
              value={form.variant}
              onChange={(e) => set("variant", e.target.value)}
              autoComplete="off"
              aria-describedby={describedBy}
            />
          )}
        </Field>

        <div className="row">
          <Field name="model_year" label="Model year" error={errors.model_year}>
            {({ id, describedBy }) => (
              <input
                id={id}
                inputMode="numeric"
                value={form.model_year}
                onChange={(e) => set("model_year", e.target.value)}
                placeholder="2018"
                aria-invalid={!!errors.model_year}
                aria-describedby={describedBy}
              />
            )}
          </Field>
          <Field name="mileage" label="Mileage (km)" error={errors.mileage}>
            {({ id, describedBy }) => (
              <input
                id={id}
                inputMode="numeric"
                value={form.mileage}
                onChange={(e) => set("mileage", e.target.value)}
                placeholder="65000"
                aria-invalid={!!errors.mileage}
                aria-describedby={describedBy}
              />
            )}
          </Field>
        </div>

        <div className="row">
          <Field
            name="engine_capacity"
            label="Engine size (cc)"
            optional
            hint="Leave empty for electric cars or if you are not sure."
            error={errors.engine_capacity}
          >
            {({ id, describedBy }) => (
              <input
                id={id}
                inputMode="numeric"
                value={form.engine_capacity}
                onChange={(e) => set("engine_capacity", e.target.value)}
                placeholder="1800"
                aria-invalid={!!errors.engine_capacity}
                aria-describedby={describedBy}
              />
            )}
          </Field>
          <Field name="fuel_type" label="Fuel" error={errors.fuel_type}>
            {({ id, describedBy }) => (
              <select
                id={id}
                value={form.fuel_type}
                onChange={(e) => set("fuel_type", e.target.value as FuelType)}
                aria-describedby={describedBy}
              >
                {meta.fuel_types.map((f) => (
                  <option key={f} value={f}>
                    {f === "Unknown" ? "Not sure" : f}
                  </option>
                ))}
              </select>
            )}
          </Field>
        </div>

        <div className="row">
          <Radios
            name="transmission"
            legend="Transmission"
            options={meta.transmissions}
            value={form.transmission}
            error={errors.transmission}
            onChange={(v) => set("transmission", v)}
          />
          <Radios
            name="assembly"
            legend="Assembly"
            options={meta.assemblies}
            value={form.assembly}
            error={errors.assembly}
            onChange={(v) => set("assembly", v)}
          />
        </div>

        <div className="row">
          <Field name="city" label="City" error={errors.city}>
            {({ id, describedBy }) => (
              <>
                <input
                  id={id}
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
                  list={`${id}-regs`}
                  value={form.registered_in}
                  disabled={form.unregistered}
                  onChange={(e) => set("registered_in", e.target.value)}
                  placeholder="Lahore or Punjab"
                  autoComplete="off"
                  aria-invalid={!!errors.registered_in}
                  aria-describedby={describedBy}
                />
                <datalist id={`${id}-regs`}>
                  {meta.registered_in.map((r) => (
                    <option key={r} value={r} />
                  ))}
                </datalist>
                <label className="check">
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
        </div>

        <Field name="color" label="Colour" optional error={errors.color}>
          {({ id, describedBy }) => (
            <select
              id={id}
              value={form.color}
              onChange={(e) => set("color", e.target.value)}
              aria-describedby={describedBy}
            >
              <option value="">Not specified</option>
              {COLORS.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          )}
        </Field>

        <button type="submit" className="primary" disabled={busy}>
          {busy ? "Estimating…" : "Estimate price"}
        </button>
      </fieldset>
    </form>
  );
}

interface RadiosProps<T extends string> {
  name: string;
  legend: string;
  options: T[];
  value: T | "";
  error?: string;
  onChange: (value: T) => void;
}

function Radios<T extends string>({ name, legend, options, value, error, onChange }: RadiosProps<T>) {
  const id = useId();
  return (
    <div className={`field${error ? " has-error" : ""}`} data-field={name}>
      <fieldset className="radios" aria-describedby={error ? `${id}-error` : undefined}>
        <legend>{legend}</legend>
        <div className="segmented">
          {options.map((option) => (
            <label key={option} className={value === option ? "selected" : undefined}>
              <input
                type="radio"
                name={name}
                value={option}
                checked={value === option}
                onChange={() => onChange(option)}
              />
              {option}
            </label>
          ))}
        </div>
      </fieldset>
      {error && (
        <p className="error" id={`${id}-error`} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
