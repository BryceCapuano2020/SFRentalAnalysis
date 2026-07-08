// Terms of use — informational-site terms. Fully static: no API calls.

export function Terms() {
  return (
    <div className="prose">
      <div className="eyebrow">Terms</div>
      <h1 className="page-title">Terms of use</h1>
      <p className="page-desc">
        Plain-language summary of how this site is meant to be used. Not a
        substitute for reading the details below.
      </p>

      <section className="section section-first">
        <div className="section-head">
          <div className="eyebrow">Purpose</div>
          <h2 className="section-title">Informational only</h2>
        </div>
        <p>
          This site is an educational, informational dashboard on San
          Francisco rental listings. It is not professional, legal, or
          financial advice, and it is not a substitute for doing your own
          diligence before signing a lease or sending anyone money.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">No warranty</div>
          <h2 className="section-title">Data may be inaccurate or stale</h2>
        </div>
        <p>
          The site is provided &quot;as is,&quot; with no warranty of any
          kind. Listings, prices, and derived statistics can be wrong,
          incomplete, or out of date — see{' '}
          <a href="/methodology">Methodology</a> for known limitations.
          Verify anything material independently before relying on it.
        </p>
      </section>

      {/*
        Limitation of liability + governing law below are placeholder terms,
        not drafted by a lawyer. Have counsel review before relying on them
        for public launch.
      */}
      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Limitation of liability</div>
          <h2 className="section-title">Liability is capped</h2>
        </div>
        <p>
          To the maximum extent permitted by law, the site is provided as is
          and the operator is not liable for indirect, incidental, or
          consequential damages, or for any loss arising from reliance on
          the data or from a rental transaction or scam interaction
          connected to a listing found here. Because the site is free, the
          operator&apos;s total aggregate liability for any claim is limited
          to US$100 or the amount you paid to use the site, whichever is
          greater.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Third-party content</div>
          <h2 className="section-title">Not affiliated with Craigslist</h2>
        </div>
        <p>
          This site is an independent, unofficial project. It is not
          affiliated with, endorsed by, or sponsored by Craigslist or any
          listing source. Listings are third-party content collected from
          public posts; the operator of this site doesn&apos;t write, vet,
          or vouch for them.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Safety</div>
          <h2 className="section-title">No listing is guaranteed legitimate</h2>
        </div>
        <p>
          Listings pass automated scam filtering, but that filter is
          imperfect — it catches common patterns, not everything. A listing
          appearing here is not confirmation it&apos;s real. Never wire
          money, send a deposit before seeing a unit in person, or share
          financial details with a landlord or agent you haven&apos;t
          verified.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Acceptable use</div>
          <h2 className="section-title">No scraping or bulk redistribution</h2>
        </div>
        <p>
          Don&apos;t scrape, crawl, or bulk-extract data from this site, and
          don&apos;t redistribute or republish its content at scale. Normal
          browsing and personal reference use is fine.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Changes</div>
          <h2 className="section-title">The service may change or stop</h2>
        </div>
        <p>
          The operator of this site may modify, suspend, or discontinue it,
          or these terms, at any time without notice.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Governing law</div>
          <h2 className="section-title">California law applies</h2>
        </div>
        <p>
          These terms are governed by the laws of the State of California,
          without regard to conflict-of-law rules. Any dispute arising from
          these terms or the site is subject to the exclusive jurisdiction
          of the courts located in San Francisco County, California.
        </p>
      </section>
    </div>
  );
}
