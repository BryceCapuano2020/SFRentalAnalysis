// Methodology — the site's data-scope & accuracy disclosure. Fully static:
// no API calls, no derived-score explanations (the leverage feature this
// page once documented has been removed). Read this before treating any
// number elsewhere on the site as more than a directional signal.

export function Methodology() {
  return (
    <div className="prose">
      <div className="eyebrow">Methodology</div>
      <h1 className="page-title">What this data is — and isn&apos;t</h1>
      <p className="page-desc">
        Informational only — not professional or financial advice, and
        accuracy is not guaranteed. Read the scope and caveats below before
        leaning on any number here.
      </p>

      <section className="section section-first">
        <div className="section-head">
          <div className="eyebrow">Source & scope</div>
          <h2 className="section-title">Craigslist only</h2>
        </div>
        <p>
          Every listing on this site comes from Craigslist. That misses
          professionally managed and higher-end buildings and skews toward
          small-landlord stock. Treat these figures as a directional read on
          the Craigslist sub-market — not the whole San Francisco rental
          market.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Filtering</div>
          <h2 className="section-title">Scam filtering skews medians upward</h2>
        </div>
        <p>
          Listings pass a two-stage scam gate — fast rules, then an LLM
          review for the ambiguous middle — before they ever appear. On
          Craigslist, a price far below market is usually a scam signal, not
          a deal, so filtering removes it. That means the medians published
          here run higher than the raw, unfiltered Craigslist stream.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Dedup</div>
          <h2 className="section-title">Reposts are grouped, not double-counted</h2>
        </div>
        <p>
          Suspected relists of the same unit are clustered together by
          location and text similarity, so a unit the market keeps rejecting
          doesn&apos;t inflate the active listing count or read as fresh
          supply.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Freshness</div>
          <h2 className="section-title">Data lags the live market</h2>
        </div>
        <p>
          Listings are collected by an automated scraper on a fixed interval,
          not in real time. If a scrape run is delayed, paused, or fails, the
          data shown here can lag what&apos;s actually posted on Craigslist
          right now.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Time on market</div>
          <h2 className="section-title">Days-on-market understates true tenancy length</h2>
        </div>
        <p>
          Time-on-market is measured among listings that have already left
          the market — still-active listings aren&apos;t counted, so the
          published median understates how long a typical unit actually
          takes to rent, more so for slower-moving segments. Because
          delisting is inferred from a listing disappearing across several
          scrape cycles, a gap in scraping can also make some listings look
          like they lingered longer than they did.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Sample size</div>
          <h2 className="section-title">Thin samples are suppressed, not faked</h2>
        </div>
        <p>
          Medians and comps are only published for neighborhood × bedroom
          buckets with enough active listings to be meaningful; thinner
          buckets are shown as &quot;too few comps&quot; rather than a
          misleading point estimate. A listing disappearing from the site is
          also not confirmation it rented — posts get pulled or expire for
          many reasons.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Data retention</div>
          <h2 className="section-title">Listing text isn&apos;t kept forever</h2>
        </div>
        <p>
          The full ad text behind a listing is retained only while it&apos;s
          relevant — active, or recently delisted — for duplicate-listing
          detection and scam review. Once a listing has been off Craigslist
          long enough to be archived, its ad text is dropped; only the
          structured fields (price, beds, location, dates) are kept.
        </p>
      </section>
    </div>
  );
}
