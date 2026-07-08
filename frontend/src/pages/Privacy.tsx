// Privacy — what this read-only dashboard does and doesn't collect. Fully
// static: no API calls. Keep claims here truthful to the implementation.

export function Privacy() {
  return (
    <div className="prose">
      <div className="eyebrow">Privacy</div>
      <h1 className="page-title">Privacy</h1>
      <p className="page-desc">
        This is a public, read-only dashboard. There&apos;s no account
        system, and the site doesn&apos;t collect personal data from
        visitors.
      </p>

      <section className="section section-first">
        <div className="section-head">
          <div className="eyebrow">Accounts</div>
          <h2 className="section-title">No sign-up, no accounts</h2>
        </div>
        <p>
          There&apos;s nothing to log in to. The site has no user accounts,
          profiles, or authentication, so it has nothing tied to you to
          store.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Tracking</div>
          <h2 className="section-title">No analytics or ad trackers</h2>
        </div>
        <p>
          This site runs no analytics, advertising, or third-party tracking
          scripts, and sets no cookies or local storage to identify
          visitors. Your browsing here isn&apos;t tracked by this site.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Listing data</div>
          <h2 className="section-title">Map locations are approximate</h2>
        </div>
        <p>
          Listing coordinates shown on the map are rounded to roughly 110
          meters before they&apos;re served, so exact addresses aren&apos;t
          exposed. This site doesn&apos;t collect structured contact fields
          (phone, email, reply-to) — only price, beds, location, and dates
          are served. The raw listing text is stored at rest, and a
          poster&apos;s contact info is sometimes embedded in that free
          text; it&apos;s never shown on this site, it&apos;s redacted
          before being sent to any automated classifier, and it&apos;s
          deleted after roughly 365 days.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Server logs</div>
          <h2 className="section-title">Standard infrastructure logs only</h2>
        </div>
        <p>
          Like most web servers, the hosting infrastructure may keep
          routine request logs (e.g. IP address, requested path) for
          operational and security purposes. These aren&apos;t used for
          tracking or shared with third parties.
        </p>
      </section>

      <section className="section">
        <div className="section-head">
          <div className="eyebrow">Changes</div>
          <h2 className="section-title">This page may be updated</h2>
        </div>
        <p>
          If what this site collects ever changes, this page will be
          updated to reflect it. Privacy questions or requests to remove a
          listing:{' '}
          <a href="mailto:bryce.capuano@gmail.com">
            bryce.capuano@gmail.com
          </a>
          .
        </p>
      </section>
    </div>
  );
}
