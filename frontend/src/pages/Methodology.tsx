const DEFINITIONS: [string, string][] = [
  ['Source', 'Craigslist listings only.'],
  ['Median rent', 'Middle asking price of active listings.'],
  ['p25 to p75', 'Middle half of asking prices.'],
  ['Days on market', 'First seen to delisted.'],
  ['Delisted', 'Gone for several scrapes.'],
  ['Reposts', 'Relists of one unit, grouped.'],
  ['Thin sample', 'Fewer than 5 listings.'],
  ['Refresh', 'Scraped on a fixed interval.'],
];

export function Methodology() {
  return (
    <div className="prose">
      <h1 className="page-title">Methodology</h1>
      <dl className="definitions">
        {DEFINITIONS.map(([term, text]) => (
          <div key={term} className="definition">
            <dt>{term}</dt>
            <dd>{text}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
