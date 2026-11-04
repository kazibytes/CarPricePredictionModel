import { DATA_PERIOD } from "../lib/data";
import { formatPercent, groupDigits } from "../lib/format";
import { useApp } from "../state";

function trainedOn(iso: string | null | undefined): string | undefined {
  if (!iso) return undefined;
  const date = new Date(iso);
  return Number.isNaN(date.getTime())
    ? undefined
    : date.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}

export function AboutPage() {
  const { meta } = useApp();
  const ready = meta.status === "ready" ? meta.meta : undefined;
  const info = ready?.model_info;
  const dash = "–";
  const coverage = Math.round((ready?.nominal_range_coverage ?? 0.8) * 100);

  const facts: [string, string][] = [
    ["Listings in training data", info?.trained_on_listings != null ? groupDigits(info.trained_on_listings) : dash],
    ["Details you enter", "11, plus an optional variant"],
    ["Typical error on unseen listings", info?.typical_error != null ? formatPercent(info.typical_error) : dash],
    ["Estimates within 10% of the asking price", info?.within_10pct != null ? formatPercent(info.within_10pct, 0) : dash],
    ["Range shown", `${coverage}% of comparable listings`],
    ["Source", `PakWheels listings, ${DATA_PERIOD}`],
    ["Model version", ready?.model_version ?? dash],
    ["Trained", trainedOn(info?.trained_at) ?? dash],
  ];

  return (
    <div className="page page-about">
      <p className="eyebrow">About the model</p>
      <h1 className="page-title">How the estimate works</h1>

      <p className="prose">
        The model learned from used-car listings posted across Pakistan. It reads the details you enter — make,
        model, year, mileage, city, registration, engine type and capacity, transmission, color and assembly,
        and the variant if you give one — and returns the asking price sellers typically set for a car like
        yours.
      </p>

      <table className="facts">
        <tbody>
          {facts.map(([label, value]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td>{value}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <section className="about-section" aria-labelledby="confidence-title">
        <h2 id="confidence-title">Reading the confidence label</h2>
        <p>
          The range always covers {coverage}% of comparable listings. How wide it is tells you how sure the
          model is about this particular car. We measured it on thousands of listings the model never saw:
        </p>
        <ul>
          <li>
            <strong>High</strong>: the range is narrow (under 17% of the price). Typically off by about 3%.
          </li>
          <li>
            <strong>Medium</strong>: a typical range (17% to 30%). Typically off by about 6%.
          </li>
          <li>
            <strong>Low</strong>: a wide range (over 30%): an unusual car or a thin part of the market.
            Typically off by about 11%.
          </li>
        </ul>
        <p>It is a label, not a probability.</p>
      </section>

      <p className="fine-print">
        Estimates reflect asking prices, not final sale prices. Rare trims and heavily modified cars may fall
        outside the range. Condition and accident history are not taken into account.
      </p>

      <section className="about-section" aria-labelledby="privacy-title">
        <h2 id="privacy-title">Privacy</h2>
        <p>
          There are no accounts. We save the car details you enter and any price you send us as feedback,
          together with a random id stored in your browser. We do not ask for your name or contact details and
          use no tracking or advertising cookies. The site makes no requests to third parties.
        </p>
        <p>
          Records of estimates are deleted after about six months unless you sent feedback on them; the random
          id is removed after four months and free-text notes after three. Estimates you save to History stay
          in this browser only; clearing the site's data removes them.
        </p>
      </section>
    </div>
  );
}
