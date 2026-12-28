import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("operator overview metrics use tenant-scoped backend endpoints, not simulated values", async () => {
  const component = await read("../src/components/operator-overview-metrics.tsx");
  assert.match(component, /getSubscriberDirectory\(\{ limit: 1, offset: 0 \}/);
  assert.match(component, /getSessionSummary\(signal\)/);
  assert.match(component, /Promise\.allSettled/);
  assert.match(component, /API data unavailable/);
  assert.match(component, /Unavailable values are not estimated/);
});

test("operator overview refresh is abortable and reports data freshness", async () => {
  const component = await read("../src/components/operator-overview-metrics.tsx");
  assert.match(component, /new AbortController\(\)/);
  assert.match(component, /return \(\) => controller\.abort\(\)/);
  assert.match(component, /Last updated/);
  assert.match(component, /Refresh metrics/);
});

test("overview page uses live metric component instead of placeholder metric cards", async () => {
  const page = await read("../src/app/page.tsx");
  assert.match(page, /OperatorOverviewMetrics/);
  assert.doesNotMatch(page, /metrics\.map\(\(metric\) => <MetricCard/);
});

test("session dashboard exposes an explicit refresh action without bypassing its loading state", async () => {
  const page = await read("../src/app/sessions/page.tsx");
  assert.match(page, /onPress=\{\(\) => void refresh\(\)\}/);
  assert.match(page, /isDisabled=\{loading\}/);
  assert.match(page, /Last accounting update/);
});
