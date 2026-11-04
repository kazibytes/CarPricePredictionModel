import { Mark } from "../components/Logo";
import { formatPercent, groupDigits } from "../lib/format";
import { useApp } from "../state";

const FEATURED_MAKES = ["Toyota", "Suzuki", "Honda", "Daihatsu", "KIA", "Hyundai", "Changan", "MG"];

export function HomePage() {
  const { meta } = useApp();
  const info = meta.status === "ready" ? meta.meta.model_info : undefined;
  const known = meta.status === "ready" ? new Set(meta.meta.makes) : undefined;
  const makes = FEATURED_MAKES.filter((make) => !known || known.has(make));

  const listings = info?.trained_on_listings;
  return (
    <>
      <section className="hero" aria-labelledby="home-title">
        <Mark size={96} />
        <h1 id="home-title">The fair asking price for any used car in Pakistan.</h1>
        <p>
          Enter a few details. Get an estimate learned from{" "}
          {listings != null ? groupDigits(listings) : "tens of thousands of"} real listings nationwide — no
          sign-up needed.
        </p>
        <a className="btn btn-primary btn-large" href="#/estimate">
          Estimate a price
        </a>
      </section>

      <section className="stats" aria-label="About the model">
        <div>
          <p className="stat-label">Listings learned from</p>
          <p className="stat-value">{listings != null ? groupDigits(listings) : "–"}</p>
          <p className="stat-note">PakWheels asking prices</p>
        </div>
        <div>
          <p className="stat-label">Typical error</p>
          <p className="stat-value">{info?.typical_error != null ? formatPercent(info.typical_error) : "–"}</p>
          <p className="stat-note">median, on unseen listings</p>
        </div>
        <div>
          <p className="stat-label">Within 10% of the asking price</p>
          <p className="stat-value">{info?.within_10pct != null ? formatPercent(info.within_10pct, 0) : "–"}</p>
          <p className="stat-note">of unseen listings</p>
        </div>
      </section>

      <ul className="makes" aria-label="Popular makes">
        {makes.map((make) => (
          <li key={make}>{make}</li>
        ))}
      </ul>
    </>
  );
}
