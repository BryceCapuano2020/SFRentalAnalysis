-- Clean Craigslist markdown emphasis (**bold**) that leaked into titles before
-- scraper/detail.py stripped it at parse time. Idempotent: the LIKE guard makes
-- reruns no-ops, and replace() removes every occurrence.
UPDATE listings SET title = replace(title, '**', '') WHERE title LIKE '%**%';
