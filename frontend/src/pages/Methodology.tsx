// Methodology — the credibility artifact. Typeset like a methods section: the
// leverage model is rendered live from GET /api/meta/methodology (components,
// tier rule, caveats), followed by hand-written notes documenting every OTHER
// derived number the site shows. House rule throughout: components not black-box
// scores, thresholds are named constants mirrored from code, data limits stated.

import { useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import { useMethodology } from '../api/queries';
import type { MethodologyComponent } from '../api/types';

export function Methodology() {
  const { data, isLoading, isError } = useMethodology();
  const { hash } = useLocation();

  // Deep links (e.g. /methodology#leverage) land via client-side routing, which
  // doesn't trigger the browser's native scroll-to-fragment — do it ourselves.
  // Targets below are unconditionally rendered, but #scam/#trends sit below the
  // data-dependent block, so wait for load — else a smooth scroll can lock onto
  // a pre-load offset and settle short once that block's content pushes them down.
  useEffect(() => {
    if (!hash || isLoading) return;
    const reduceMotion = window.matchMedia?.(
      '(prefers-reduced-motion: reduce)',
    ).matches;
    document.getElementById(hash.slice(1))?.scrollIntoView({
      block: 'start',
      behavior: reduceMotion ? 'auto' : 'smooth',
    });
  }, [hash, isLoading]);

  return (
    <div className="meth">
      <header className="meth-head" id="leverage">
        <div className="eyebrow">Methodology</div>
        <h1 className="meth-title">How leverage is scored</h1>
        <p className="meth-intro">
          Every number on this site is derived from our own tracking — listings
          come from Craigslist, the analysis is ours. We publish the recipe on
          purpose. Negotiation leverage is not a black-box score: it is five
          named components, each read with its own sample size, combined by a
          rule you can check below. Thresholds are constants in code, not tuned
          knobs. And where the data is thin, we say so rather than fake
          confidence.
        </p>
      </header>

      {/* Static: source disclosure comes first — the reader should know the
          data's scope before any derived number below carries weight. */}
      <section className="meth-section">
        <div className="eyebrow">Source & scope</div>
        <h2 className="meth-h2">What this data is — and isn't</h2>
        <p className="meth-lede">
          Every number here comes from <b>Craigslist listings only</b>. That
          misses professionally managed and higher-end buildings and skews
          toward small-landlord stock. Scam filtering removes far-below-market
          posts, so published medians run higher than the raw Craigslist
          stream. Treat these figures as a directional read of the Craigslist
          sub-market, not the whole SF rental market.
        </p>
      </section>

      {isLoading && <div className="state">Loading…</div>}
      {isError && (
        <div className="state err">
          Methodology spec unavailable — the API is unreachable.
        </div>
      )}

      {data && (
        <>
          <section className="meth-section">
            <div className="eyebrow">The leverage model</div>
            <h2 className="meth-h2">Five components</h2>
            <p className="meth-lede">
              Each listing carries these five signals with their raw inputs. A
              signal only counts when its data threshold is met; otherwise it
              renders muted and is excluded from grading.
            </p>
            <div className="meth-components">
              {data.components.map((c) => (
                <Component key={c.name} c={c} />
              ))}
            </div>
          </section>

          <section className="meth-section">
            <div className="eyebrow">The tier rule</div>
            <h2 className="meth-h2">From signals to a tier</h2>
            <p className="meth-lede">{data.tiers.rule}</p>
            <ul className="meth-points">
              {data.tiers.points.map((p) => (
                <li key={p} className="mono">
                  {p}
                </li>
              ))}
            </ul>
            <div className="meth-tiers">
              <TierRow
                cls="strong"
                label="Strong leverage"
                detail={`${data.tiers.strong_min_points}+ points`}
              />
              <TierRow
                cls="moderate"
                label="Moderate leverage"
                detail={`${data.tiers.moderate_min_points}+ points`}
              />
              <TierRow cls="limited" label="Limited leverage" detail="0 points" />
              <TierRow
                cls="null"
                label="Insufficient data"
                detail={data.tiers.insufficient_data.reason}
              />
            </div>
          </section>

          <section className="meth-section">
            <div className="eyebrow">Honesty</div>
            <h2 className="meth-h2">Caveats we hold ourselves to</h2>
            <ul className="meth-caveats">
              {data.caveats.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          </section>
        </>
      )}

      <StaticNotes />
    </div>
  );
}

function Component({ c }: { c: MethodologyComponent }) {
  return (
    <article className="meth-comp">
      <h3 className="meth-comp-name mono">{c.name}</h3>
      <p className="meth-comp-desc">{c.description}</p>
      <div className="meth-comp-grid">
        <div>
          <div className="meth-label">Inputs</div>
          <ul className="meth-inputs">
            {c.inputs.map((i) => (
              <li key={i} className="mono">
                {i}
              </li>
            ))}
          </ul>
        </div>
        <div>
          <div className="meth-label">Thresholds</div>
          <table className="meth-thresholds">
            <tbody>
              {Object.entries(c.thresholds).map(([k, v]) => (
                <tr key={k}>
                  <td className="mono">{k}</td>
                  <td className="mono num">{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </article>
  );
}

function TierRow({
  cls,
  label,
  detail,
}: {
  cls: string;
  label: string;
  detail: string;
}) {
  return (
    <div className="meth-tier-row">
      <span className={`ld-tier tier-${cls}`}>{label}</span>
      <span className="meth-tier-detail">{detail}</span>
    </div>
  );
}

// Hand-written notes on the OTHER derived numbers the site shows. Concise by
// design — each answers "how is this computed and where does it stop being
// trustworthy". Kept in sync with the engine by hand (these have no endpoint).
function StaticNotes() {
  return (
    <section className="meth-section meth-static">
      <div className="eyebrow">The rest of the numbers</div>
      <h2 className="meth-h2">Everything else we derive</h2>

      <Note title="Comps & vs-market">
        Price percentiles and medians are computed per{' '}
        <b>neighborhood × beds</b> bucket over <b>active</b> listings only. A
        bucket needs a <span className="mono">minimum sample of 4</span> before
        we publish a median, IQR, or percentile — thinner buckets render as
        “too few comps to place” rather than a misleading point estimate.
      </Note>

      <Note title="Trend composition" id="trends">
        The rent-trend chart's median is computed only over listings we'd
        already scraped as of each point in time — and our coverage is still
        growing week over week. Movement in the early part of the window can
        reflect <b>which neighborhoods and unit sizes had accrued enough
        listings to be counted</b>, not a real shift in rents. Read
        short-window slopes cautiously; the trend gets more reliable as the
        sample matures.
      </Note>

      <Note title="Repost grouping">
        Suspected relists of the same unit are clustered by{' '}
        <b>location plus text similarity</b> — near-identical titles/bodies at
        the same coordinates chain into one repost group. Group size and total
        group market-time are a <i>persistence</i> signal (a unit the market
        keeps rejecting), never counted as fresh supply.
      </Note>

      <Note title="Days on market">
        Days-on-market runs from the <b>earliest of the posted date or our
        first sighting</b> to delisting (or now). It is{' '}
        <b>group-aware</b>: for a repost chain we can show the unit’s total
        churn across relistings, not just the current post’s age.
      </Note>

      <Note title="Scam gate" id="scam">
        Listings pass a <b>two-stage gate</b> before storage: high-precision
        rules first, then an LLM adjudicates the ambiguous middle. Either way,
        a rejected listing is <b>never shown</b> — so if a listing has no
        intelligence page, it was filtered at ingest. LLM-stage rejects are
        never stored at all, just a content-free ledger row (id + reason
        code). Rule-stage hard rejects (e.g. an implausible price) are kept
        <b> unpublished for 30 days</b> for accuracy auditing — so a wrongful
        reject can be measured and reversed — then permanently deleted; only
        the content-free ledger entry survives long-term. On Craigslist a
        far-below-market price is a scam signal, not a deal.
      </Note>

      <Note title="Honest-data policy">
        Sample size <span className="mono">n</span> is shown everywhere a
        statistic appears; thin buckets are dimmed rather than dropped silently;
        and a delisting is <b>never</b> reported as a confirmed rental — a post
        can vanish for many reasons. Trends accrue from launch day, so early
        windows are short by nature.
      </Note>
    </section>
  );
}

function Note({
  title,
  id,
  children,
}: {
  title: string;
  id?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="meth-note" id={id}>
      <h3 className="meth-note-title">{title}</h3>
      <p className="meth-note-body">{children}</p>
    </div>
  );
}
