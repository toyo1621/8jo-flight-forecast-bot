import assert from 'node:assert/strict';
import test from 'node:test';
import {comparisonText, endedToday, findScore, fresh} from '../static/flight-score.js';

const date = '2026-12-16';
const flight = 'ANA1893';
const now = Date.parse('2026-12-16T09:30:00+09:00');
const entry = {
  date, flight, score: 0, status: 'available', display_until: '2026-12-16T10:00:00+09:00',
  detail_url: 'https://toyo1621.github.io/8jo-flight-forecast-bot/forecast/2026-12-16/#flight-2026-12-16-ANA1893',
};
const data = {
  version: 1, route: 'HND-HAC', updated_at: '2026-12-16T09:00:00+09:00',
  generated_at: '2026-12-16T09:05:00+09:00', expires_at: '2026-12-16T11:30:00+09:00',
  flights: [entry],
};

test('selects by flight and service date in JST, keeping zero', () => {
  assert.equal(findScore(data, date, flight, now).score, 0);
  assert.equal(findScore(data, '2026-12-17', flight, now), null);
  assert.equal(findScore(data, date, 'ANA1894', now), null);
  assert.equal(findScore({...data, route: 'HAC-HND'}, date, flight, now), null);
});

test('checks both expiry times and treats a future build as unavailable', () => {
  assert.equal(fresh(data, Date.parse(data.expires_at)), false);
  assert.equal(fresh(data, Date.parse(data.updated_at)), false);
  assert.equal(fresh({...data, updated_at: null}, now), false);
  assert.equal(findScore(data, date, flight, Date.parse(entry.display_until)), null);
});

test('rejects invalid scores, cancelled entries and untrusted detail links', () => {
  for (const bad of [{score: NaN}, {score: null}, {score: 98}, {score: '88'},
                     {status: 'cancelled'}, {detail_url: 'https://example.org/'}, {display_until: null}]) {
    assert.equal(findScore({...data, flights: [{...entry, ...bad}]}, date, flight, now), null);
  }
});

test('labels both model scores and distinguishes zero from missing', () => {
  const row = {...entry, model_scores: {GFS: 0, ECMWF: 96.3}};
  assert.equal(comparisonText(row), 'GFS 0.0　ECMWF 96.3');
  assert.equal(comparisonText({...entry, model_scores: {ECMWF: null}}), 'GFS —　ECMWF —');
  assert.equal(comparisonText({...row, status: 'expired'}), '');
  assert.equal(comparisonText(entry), '');
});

test('recognizes both published and elapsed display cutoffs on the JST service date', () => {
  assert.equal(endedToday(entry, now), false);
  assert.equal(endedToday(entry, Date.parse(entry.display_until)), true);
  assert.equal(endedToday({...entry, status: 'expired', display_until: null}, now), true);
  assert.equal(endedToday({...entry, status: 'cancelled'}, now), false);
  assert.equal(endedToday(entry, Date.parse('2026-12-17T00:00:00+09:00')), false);
});
