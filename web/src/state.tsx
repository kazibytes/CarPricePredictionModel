import { createContext, useCallback, useContext, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { ApiError } from "./api";
import type { Api } from "./api";
import { useMeta } from "./hooks/useMeta";
import type { MetaState } from "./hooks/useMeta";
import { toCarDetails } from "./lib/car";
import type { CarDetails } from "./lib/car";
import { getClientId } from "./lib/clientId";
import { buildRequest, EMPTY_FORM } from "./lib/form";
import type { FormState } from "./lib/form";
import { addToHistory, loadHistory, storeHistory } from "./lib/history";
import type { SavedEstimate } from "./lib/history";
import { navigate } from "./router";
import type { Factor, PredictResponse } from "./types";

/** An estimate made during this visit. */
export interface Entry {
  id: string;
  car: CarDetails;
  result: PredictResponse;
  /** round trip to the server, milliseconds */
  ms: number;
}

/** What the compare page needs from either an estimate or a saved one. */
export interface CompareItem {
  id: string;
  car: CarDetails;
  price: number;
  low: number;
  high: number;
  confidence?: SavedEstimate["confidence"];
  factors?: Factor[];
}

export type Slot = "a" | "b";

export function toCompareItem(source: Entry | SavedEstimate): CompareItem {
  if ("result" in source) {
    const { result } = source;
    return {
      id: source.id,
      car: source.car,
      price: result.predicted_price,
      low: result.price_low,
      high: result.price_high,
      confidence: result.confidence,
      factors: result.factors,
    };
  }
  return {
    id: source.id,
    car: source.car,
    price: source.price,
    low: source.low,
    high: source.high,
    confidence: source.confidence,
    factors: source.factors,
  };
}

interface AppState {
  api: Api;
  meta: MetaState;
  retryMeta: () => void;

  form: FormState;
  setForm: (update: (current: FormState) => FormState) => void;
  busy: boolean;
  error?: string;
  serverErrors: Record<string, string>;
  estimate: (form: FormState) => Promise<void>;
  current?: Entry;
  /** Where the next estimate goes: normally the result page; a compare slot when the user is filling one. */
  fillingSlot?: Slot;
  chooseSlotFromEstimate: (slot: Slot) => void;

  history: SavedEstimate[];
  isSaved: (id: string) => boolean;
  save: (entry: Entry) => void;
  remove: (id: string) => void;
  clearHistory: () => void;

  compare: { a?: CompareItem; b?: CompareItem };
  setCompareSlot: (slot: Slot, item: CompareItem | undefined) => void;
  startCompare: (item: CompareItem) => void;
}

const Context = createContext<AppState | undefined>(undefined);

export function useApp(): AppState {
  const value = useContext(Context);
  if (!value) throw new Error("useApp must be used inside <AppProvider>");
  return value;
}

export function AppProvider({ api, children }: { api: Api; children: ReactNode }) {
  const { state: meta, retry: retryMeta } = useMeta(api);
  const [form, setFormState] = useState<FormState>(EMPTY_FORM);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});
  const [current, setCurrent] = useState<Entry>();
  const [fillingSlot, setFillingSlot] = useState<Slot>();
  const [history, setHistory] = useState<SavedEstimate[]>(loadHistory);
  const [compare, setCompare] = useState<{ a?: CompareItem; b?: CompareItem }>({});

  const setForm = useCallback((update: (current: FormState) => FormState) => setFormState(update), []);

  const estimate = useCallback(
    async (submitted: FormState) => {
      setBusy(true);
      setError(undefined);
      setServerErrors({});
      try {
        const request = buildRequest(submitted, getClientId());
        const started = performance.now();
        const result = await api.predict(request);
        const entry: Entry = {
          id: result.request_id,
          car: toCarDetails(request),
          result,
          ms: Math.max(1, Math.round(performance.now() - started)),
        };
        setCurrent(entry);
        if (fillingSlot) {
          setCompare((c) => ({ ...c, [fillingSlot]: toCompareItem(entry) }));
          setFillingSlot(undefined);
          navigate("/compare");
        } else {
          navigate("/result");
        }
      } catch (e) {
        if (e instanceof ApiError && e.kind === "validation") setServerErrors(e.fieldErrors);
        setError(e instanceof ApiError ? e.message : "Something went wrong. Please try again.");
      } finally {
        setBusy(false);
      }
    },
    [api, fillingSlot],
  );

  const save = useCallback((entry: Entry) => {
    setHistory((items) => {
      const next = addToHistory(items, {
        id: entry.id,
        savedAt: new Date().toISOString(),
        car: entry.car,
        price: entry.result.predicted_price,
        low: entry.result.price_low,
        high: entry.result.price_high,
        confidence: entry.result.confidence,
        factors: entry.result.factors,
        modelVersion: entry.result.model_version,
      });
      storeHistory(next);
      return next;
    });
  }, []);

  const remove = useCallback((id: string) => {
    setHistory((items) => {
      const next = items.filter((item) => item.id !== id);
      storeHistory(next);
      return next;
    });
  }, []);

  const clearHistory = useCallback(() => {
    setHistory([]);
    storeHistory([]);
  }, []);

  const value = useMemo<AppState>(
    () => ({
      api,
      meta,
      retryMeta,
      form,
      setForm,
      busy,
      error,
      serverErrors,
      estimate,
      current,
      fillingSlot,
      chooseSlotFromEstimate: (slot) => {
        setFillingSlot(slot);
        setError(undefined);
        navigate("/estimate");
      },
      history,
      isSaved: (id) => history.some((item) => item.id === id),
      save,
      remove,
      clearHistory,
      compare,
      setCompareSlot: (slot, item) => setCompare((c) => ({ ...c, [slot]: item })),
      startCompare: (item) => {
        setCompare({ a: item });
        navigate("/compare");
      },
    }),
    [
      api,
      meta,
      retryMeta,
      form,
      setForm,
      busy,
      error,
      serverErrors,
      estimate,
      current,
      fillingSlot,
      history,
      save,
      remove,
      clearHistory,
      compare,
    ],
  );

  return <Context.Provider value={value}>{children}</Context.Provider>;
}
