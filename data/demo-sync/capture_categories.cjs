// Observe ordinary public category pages. All pagination is a click on the rendered button.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const { createHash } = require("node:crypto");
const { spawnSync } = require("node:child_process");
const { chromium } = require("playwright");

const sync = __dirname;
const home = "https://memecub.com";
const python = process.env.CATEGORY_PYTHON || "python3";
const isProbe = process.argv.includes("--check-button");
const statePath = path.join(
  sync,
  isProbe ? "category-button-result.json" : "category-capture-state.json",
);
const probeMark = isProbe
  ? JSON.parse(
      fs.readFileSync(path.join(sync, "category-rate-recovery.json"), "utf8"),
    )
  : null;
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let pace = Math.max(8000, Number(process.env.CATEGORY_INTERVAL_MS) || 8000);
let robotsText = "",
  mappedCategories = [];
const time = () => new Date().toISOString();
let lastAction = 0,
  refusal,
  refusalDetails,
  stopped = false,
  current,
  categoryPlan;

function report(state, detail = {}) {
  const event = {
    state,
    at: time(),
    pid: process.pid,
    category: current?.url || null,
    ...(probeMark ? { probe_started_at: probeMark.started_at } : {}),
    ...detail,
  };
  fs.writeFileSync(statePath + ".tmp", JSON.stringify(event));
  fs.renameSync(statePath + ".tmp", statePath);
  console.log(JSON.stringify(event));
}
function recordRefusal(res) {
  if (
    refusal ||
    new URL(res.url()).origin !== home ||
    ![401, 403, 429].includes(res.status())
  )
    return;
  const headers = res.headers(),
    pathname = new URL(res.url()).pathname;
  refusal = "HTTP " + res.status() + " on " + pathname;
  refusalDetails = {
    http_status: res.status(),
    source_path: pathname,
    retry_after: headers["retry-after"] ?? null,
    retry_after_present: Object.prototype.hasOwnProperty.call(
      headers,
      "retry-after",
    ),
    seen_at: time(),
    collection_url: current?.url ?? null,
    last_saved_page: Math.max(
      current?.number ?? 0,
      current && !current.diverged ? categoryPlan?.[current.url]?.page || 0 : 0,
    ),
    last_saved_position: Math.max(
      current?.count ?? 0,
      current && !current.diverged
        ? categoryPlan?.[current.url]?.positions || 0
        : 0,
    ),
    displayed_page: current?.number ?? 0,
    displayed_position: current?.count ?? 0,
  };
  report("paused", { reason: refusal, service: refusalDetails });
}
async function allowedAction() {
  if (stopped || refusal) throw Error(refusal || "Operator stop");
  await pause(Math.max(0, pace - (Date.now() - lastAction)));
  if (stopped || refusal) throw Error(refusal || "Operator stop");
  lastAction = Date.now();
}
function ingest(snapshot) {
  const r = spawnSync(
    python,
    [path.join(sync, "category_pages.py"), "--boost"],
    { input: JSON.stringify(snapshot), encoding: "utf8", timeout: 45000 },
  );
  if (r.status !== 0 && r.stderr.includes("last three public batches"))
    throw Error(
      "The last three public batches had identical IDs and this category remains unverified",
    );
  if (r.status !== 0)
    throw Error("Could not save observed cards: " + (r.stderr || r.error));
}
function publicOriginals(raw) {
  // Keep only public image addresses, and later use one only when the matching ID actually
  // occurs in the newly rendered DOM. No endpoint is called or replayed here.
  const found = new Map();
  for (const m of raw.matchAll(
    /https:\/\/gpic\.code-nav\.cn\/memecub\/public\/([a-z0-9]{12})\.(?:jpe?g|png|gif|webp|avif|svg)(?=["'\\\s<]|$)/gi,
  )) {
    if (found.has(m[1]) && found.get(m[1]) !== m[0]) found.set(m[1], null);
    else if (!found.has(m[1])) found.set(m[1], m[0]);
  }
  return found;
}
const selector = 'main a[href*="/meme/"]';
function button(p) {
  return p.getByRole("button", { name: /^(加载更多|Load more|Show more)$/i });
}
async function getCards(p, offset) {
  return p.locator(selector).evaluateAll(
    (links, off) =>
      links
        .filter((a) => a.querySelector("img"))
        .slice(off)
        .map((a, i) => {
          const img = a.querySelector("img");
          return {
            position: off + i + 1,
            detail_url: a.href,
            source_id: new URL(a.href).pathname.split("/").pop().slice(0, 12),
            title: img.getAttribute("alt") || a.innerText.trim(),
            thumbnail_url: img.getAttribute("src"),
          };
        }),
    offset,
  );
}
async function verifyScreen(p) {
  if (refusal) throw Error(refusal);
  if (
    /Just a moment|Checking your browser|Verify you are human|验证码/i.test(
      await p.title(),
    )
  )
    throw Error("Human verification required");
  if (!(await p.locator("main h1").count()))
    throw Error("The category heading is missing");
}
async function emptyListEvidence(p) {
  return p.locator('script[type="application/ld+json"]').evaluateAll((nodes) =>
    nodes.some((n) => {
      try {
        const j = JSON.parse(n.textContent);
        return (j["@graph"] || [j]).some(
          (v) =>
            v["@type"] === "CollectionPage" &&
            v.mainEntity?.["@type"] === "ItemList" &&
            Array.isArray(v.mainEntity.itemListElement) &&
            v.mainEntity.itemListElement.length === 0,
        );
      } catch {
        return false;
      }
    }),
  );
}
function endOfResults(raw) {
  let data;
  try {
    data = JSON.parse(raw);
  } catch {
    return "";
  }
  const envelopes = [
    data,
    data?.data,
    data?.result,
    data?.pagination,
    data?.data?.pagination,
  ];
  for (const value of envelopes) {
    if (Array.isArray(value)) {
      if (value.length === 0) return "empty results array";
      continue;
    }
    if (!value || typeof value !== "object") continue;
    for (const key of ["hasMore", "has_more", "hasNextPage"]) {
      if (value[key] === false) return key + " was false";
    }
    for (const key of ["nextCursor", "next_cursor", "nextPage"]) {
      if (
        Object.hasOwn(value, key) &&
        (value[key] === null || value[key] === "")
      )
        return key + " was empty";
    }
    for (const key of [
      "data",
      "items",
      "memes",
      "results",
      "list",
      "assets",
      "rows",
    ]) {
      if (Array.isArray(value[key]) && !value[key].length)
        return key + " contained zero cards";
    }
  }
  return "";
}
async function snapshot(
  s,
  raw,
  evidence,
  terminalHint = "",
  responseRows = [],
  observedTotal = null,
  endpointProof = null,
) {
  const p = s.page;
  await verifyScreen(p);
  const before = s.count;
  const cards = await getCards(p, before);
  const more = button(p);
  const visible = (await more.count()) === 1 && (await more.isVisible());
  let terminalEvidence = "";
  if (!visible) {
    await pause(1250);
    if ((await more.count()) && (await more.isVisible()))
      throw Error("Load more control changed while checking end");
    if (cards.length)
      terminalEvidence = "Cards settled and Load more button disappeared";
    else if (before && terminalHint)
      terminalEvidence =
        "Load more disappeared and its successful response showed " +
        terminalHint;
    else if (before)
      throw Error(
        "Cannot verify the end after a button returned no additional cards",
      );
    else if (await emptyListEvidence(p))
      terminalEvidence =
        "Public CollectionPage ItemList is empty and no Load more control is shown";
    else throw Error("Cannot verify the empty state");
  }
  if (!cards.length && visible && !endpointProof)
    throw Error("Load more is still visible and no new cards were rendered");
  const originals = publicOriginals(raw);
  const sourceRows = new Map(
    responseRows
      .filter((r) => r && typeof r.id === "string")
      .map((r) => [r.id, r]),
  );
  for (const card of cards) {
    card.original_url = originals.get(card.source_id) || null;
    const record = sourceRows.get(card.source_id);
    if (
      record &&
      card.original_url === record.url &&
      Number.isSafeInteger(record.width) &&
      Number.isSafeInteger(record.height) &&
      record.width > 0 &&
      record.height > 0
    ) {
      card.width = record.width;
      card.height = record.height;
    }
    if (card.original_url) card.evidence = evidence;
  }
  const number = s.number + 1;
  const entry = {
    collection_url: s.url,
    heading: s.heading,
    locale: s.locale,
    page_number: number,
    start_position: before + 1,
    end_position: before + cards.length,
    has_more: visible && !endpointProof,
    terminal: !visible || !!endpointProof,
    terminal_evidence: endpointProof
      ? "The button stayed visible but two normal source responses returned zero rows and the exact observed total."
      : terminalEvidence,
    terminal_basis: endpointProof
      ? "source-total"
      : !visible
        ? "rendered-end"
        : "rendered-page",
    source_total: observedTotal,
    button_visible: visible,
    receipts: endpointProof || (s.lastReceipt ? [s.lastReceipt] : []),
    observed_at: time(),
    cards,
  };
  const saved = categoryPlan[s.url]?.batches?.[number];
  const hash = createHash("sha256")
    .update(cards.map((c) => c.source_id).join(" "))
    .digest("hex");
  const replay =
    !s.diverged &&
    saved &&
    saved[0] === entry.start_position &&
    saved[1] === entry.end_position &&
    saved[2] === hash;
  if (!replay) {
    if (saved) s.diverged = true;
    ingest(entry);
  }
  s.number = number;
  s.count = entry.end_position;
  s.terminal = entry.terminal;
  report("running", {
    page_number: number,
    observed: s.count,
    added: cards.length,
    originals_in_page: cards.filter((c) => c.original_url).length,
    terminal: s.terminal,
    replayed_saved_order: !!replay,
    validated_stored_position: !s.diverged
      ? Math.max(s.count, categoryPlan[s.url]?.positions || 0)
      : s.count,
  });
  if (s.terminal) await p.close();
}
async function begin(ctx, s) {
  await allowedAction();
  s.page = await ctx.newPage();
  const p = s.page;
  p.setDefaultTimeout(12000);
  const response = await p.goto(s.url, { waitUntil: "load", timeout: 45000 });
  if (!response?.ok())
    throw Error("Category navigation HTTP " + response?.status());
  if (new URL(p.url()).pathname !== new URL(s.url).pathname)
    throw Error("Category redirected to a different page");
  s.heading = await p.locator("main h1").innerText();
  const source = await response.text();
  await snapshot(s, source, "public-category-html");
}
async function clickMore(s, diagnostic) {
  const p = s.page,
    more = button(p);
  await allowedAction();
  const bodies = [];
  let signalEmpty;
  const serverReturnedEmpty = new Promise((resolve) => {
    signalEmpty = resolve;
  });
  const sourceRequest = (req) =>
    new URL(req.url()).origin === home &&
    ["xhr", "fetch"].includes(req.resourceType());
  const requested = (req) => {
    if (sourceRequest(req)) diagnostic.sent++;
  };
  const failed = (req) => {
    if (sourceRequest(req))
      diagnostic.errors.push(req.failure()?.errorText || "");
  };
  p.on("request", requested);
  p.on("requestfailed", failed);
  // Read only the ordinary browser response already requested by this particular button.
  // The observer does not issue or replay a request and discards fields other than matching public image URLs.
  const watch = (res) => {
    if (
      new URL(res.url()).origin !== home ||
      !["xhr", "fetch"].includes(res.request().resourceType()) ||
      !res.ok() ||
      !/json/.test(res.headers()["content-type"] || "")
    )
      return;
    bodies.push(
      res
        .text()
        .then((raw) => {
          let json;
          try {
            json = JSON.parse(raw);
          } catch {
            return { raw, path: null, data: null, total: null };
          }
          const pathname = new URL(res.url()).pathname;
          const params = new URL(res.url()).searchParams,
            pagination = {};
          for (const key of ["offset", "page", "page_size", "limit", "start"]) {
            if (params.has(key) && /^\d+$/.test(params.get(key)))
              pagination[key] = Number(params.get(key));
          }
          for (const key of ["cursor", "after", "nextCursor"]) {
            if (params.has(key))
              pagination[key + "_sha256"] = createHash("sha256")
                .update(params.get(key))
                .digest("hex");
          }
          const data = Array.isArray(json?.data) ? json.data : null;
          const total =
            Number.isSafeInteger(json?.total) && json.total >= 0
              ? json.total
              : null;
          const result = { raw, path: pathname, data, total, pagination };
          if (
            data?.length === 0 &&
            total === s.count &&
            (!s.paginationPath || s.paginationPath === pathname)
          )
            signalEmpty(result);
          return result;
        })
        .catch(() => ({ raw: "", path: null, data: null, total: null })),
    );
  };
  p.on("response", watch);
  try {
    const tail = s.count
      ? await p
          .locator(selector)
          .filter({ has: p.locator("img") })
          .nth(s.count - 1)
          .getAttribute("href")
      : null;
    if (!(await more.isVisible()) || !(await more.isEnabled()))
      throw Error("Observed Load more button is unavailable");
    await more.click();
    await Promise.race([
      p.waitForFunction(
        (before) => {
          const cards = [
            ...document.querySelectorAll('main a[href*="/meme/"]'),
          ].filter((a) => a.querySelector("img"));
          const btn = [...document.querySelectorAll("main button")].some((b) =>
            /^(加载更多|Load more|Show more|Loading|加载中|正在加载)/i.test(
              b.innerText.trim(),
            ),
          );
          return cards.length > before || !btn;
        },
        s.count,
        { timeout: 28000 },
      ),
      serverReturnedEmpty.then(() => pause(1300)),
    ]);
    if (
      tail &&
      (await p
        .locator(selector)
        .filter({ has: p.locator("img") })
        .nth(s.count - 1)
        .getAttribute("href")) !== tail
    )
      throw Error("Category reordered the existing prefix");
    const results = await Promise.all(bodies);
    const received = results.map((r) => r.raw);
    const terminalHint = received.map(endOfResults).find(Boolean) || "";
    const newCards = await getCards(p, s.count);
    const visibleIds = new Set(newCards.map((c) => c.source_id));
    let result = results.find((r) =>
      r.data?.some((item) => visibleIds.has(item?.id)),
    );
    if (result) s.paginationPath = result.path;
    else
      result = results.find(
        (r) =>
          (!s.paginationPath || r.path === s.paginationPath) &&
          r.data?.length === 0 &&
          r.total === s.count,
      );
    s.lastReceipt = {
      responses: received.length,
      at: time(),
      before: s.count,
      after: s.count + newCards.length,
      path: result?.path || null,
      pagination: result?.pagination || null,
      returned: result?.data?.length ?? null,
      total: result?.total ?? null,
      http: result ? 200 : null,
      button_visible: await more.isVisible(),
      terminal_hint: terminalHint,
      found_originals: publicOriginals(received.join("\n")).size,
    };
    if (
      !newCards.length &&
      s.lastReceipt.button_visible &&
      result?.data?.length === 0 &&
      result.total === s.count
    ) {
      if (!s.emptyReceipt) {
        s.paginationPath = result.path;
        s.emptyReceipt = { ...s.lastReceipt };
        return "confirm-empty";
      }
      await snapshot(
        s,
        received.join("\n"),
        "load-more-card-data",
        terminalHint,
        [],
        result.total,
        [s.emptyReceipt, { ...s.lastReceipt }],
      );
      return;
    }
    s.emptyReceipt = null;
    await snapshot(
      s,
      received.join("\n"),
      "load-more-card-data",
      terminalHint,
      result?.data || [],
      result?.total ?? null,
    );
  } finally {
    p.off("response", watch);
    p.off("request", requested);
    p.off("requestfailed", failed);
  }
}
async function moreCards(s) {
  const diagnostic = { sent: 0, errors: [] };
  try {
    const outcome = await clickMore(s, diagnostic);
    if (outcome === "confirm-empty")
      await clickMore(s, { sent: 0, errors: [] });
  } catch (e) {
    if (refusal || stopped || !/timeout|timed out/i.test(e.message)) throw e;
    const p = s.page,
      more = button(p);
    if (
      (await p
        .locator("[role=dialog],input[type=password]")
        .filter({ visible: true })
        .count()) ||
      !(await more.isVisible()) ||
      !(await more.isEnabled()) ||
      (await getCards(p, s.count)).length
    )
      throw e;
    const transient = diagnostic.errors.some((v) =>
      /ERR_(CONNECTION_RESET|TIMED_OUT|NETWORK_CHANGED|CONNECTION_CLOSED)/.test(
        v,
      ),
    );
    if (diagnostic.sent > 0 && !transient) throw e;
    report("backoff", {
      reason: transient
        ? "Connection failed during normal pagination"
        : "No pagination request was dispatched",
      last_saved_page: s.number,
      last_saved_position: s.count,
    });
    await pause(30000);
    await clickMore(s, { sent: 0, errors: [] });
  }
}
async function directories(ctx, lang) {
  await allowedAction();
  const p = await ctx.newPage(),
    url = home + (lang === "zh" ? "/zh" : "") + "/memes";
  try {
    const r = await p.goto(url, { waitUntil: "load", timeout: 45000 });
    if (!r?.ok() || refusal) throw Error(refusal || "Directory unavailable");
    await p.locator("main h1").waitFor();
    const links = await p
      .locator('main a[href*="/c/"], main a[href^="/c/"]')
      .evaluateAll((as) =>
        [...new Set(as.map((a) => a.href))].filter((u) =>
          /^https:\/\/memecub\.com\/(?:zh\/)?c\/[a-z0-9-]+$/.test(u),
        ),
      );
    const fromMap = mappedCategories.filter((u) =>
      u.startsWith(home + (lang === "zh" ? "/zh/c/" : "/c/")),
    );
    const all = [...new Set([...fromMap, ...links])];
    if (!all.length)
      throw Error("No public category links found in the directory or sitemap");
    return all;
  } finally {
    await p.close();
  }
}
function checkRobots(urls) {
  const checked = spawnSync(
    python,
    [path.join(sync, "category_pages.py"), "--robots"],
    {
      input: JSON.stringify({ text: robotsText, urls }),
      encoding: "utf8",
    },
  );
  if (checked.status !== 0)
    throw Error(checked.stderr || "Cannot verify robots rules");
  pace = Math.max(pace, 1000 * Number(checked.stdout.trim()));
}
async function publicCategoryMap(ctx) {
  const cached = path.join(sync, "visible/category-pages/source-map.json");
  if (fs.existsSync(cached)) {
    const record = JSON.parse(fs.readFileSync(cached, "utf8"));
    if (
      Date.now() - Date.parse(record.observed_at) < 86400000 &&
      record.categories.length
    )
      return record.categories;
  }
  const index = robotsText.match(
    /^Sitemap:\s*(https:\/\/memecub\.com\/sitemap\.xml)\s*$/im,
  )?.[1];
  if (!index) throw Error("The public sitemap index could not be identified");
  async function xml(url) {
    checkRobots([url]);
    await allowedAction();
    const response = await ctx.request.get(url, {
      timeout: 45000,
      maxRedirects: 0,
    });
    recordRefusal(response);
    if (!response.ok())
      throw Error("HTTP " + response.status() + " on " + new URL(url).pathname);
    try {
      return await response.text();
    } finally {
      await response.dispose();
    }
  }
  const indexBody = await xml(index);
  const shards = [
    ...indexBody.matchAll(
      /<loc>\s*(https:\/\/memecub\.com\/sitemap\/\d+\.xml)\s*<\/loc>/g,
    ),
  ].map((m) => m[1]);
  if (!shards.length)
    throw Error("The sitemap does not advertise category shards");
  const categories = new Set();
  for (const url of shards) {
    const body = await xml(url);
    for (const m of body.matchAll(
      /<loc>\s*(https:\/\/memecub\.com\/(?:zh\/)?c\/[a-z0-9-]+)\s*<\/loc>/g,
    ))
      categories.add(m[1]);
  }
  if (!categories.size) throw Error("No categories in public sitemap");
  fs.mkdirSync(path.dirname(cached), { recursive: true });
  fs.writeFileSync(
    cached + ".tmp",
    JSON.stringify(
      { observed_at: time(), index, shards, categories: [...categories] },
      null,
      2,
    ),
  );
  fs.renameSync(cached + ".tmp", cached);
  return [...categories];
}
async function checkOneButton(ctx) {
  const target = process.env.CATEGORY_PROBE_URL,
    requestPath = process.env.CATEGORY_PROBE_PATH;
  if (
    !/^https:\/\/memecub\.com\/(?:zh\/)?c\/[a-z0-9-]+$/.test(target) ||
    target !== probeMark.collection_url ||
    requestPath !== probeMark.source_path ||
    probeMark.mode !== "normal-category-button" ||
    probeMark.state !== "probing" ||
    !probeMark.authorized ||
    Date.now() / 1000 < probeMark.due
  )
    throw Error("The recorded button check is not currently due");
  const robotsFile = path.join(
    sync,
    "visible/category-pages/public-robots.txt",
  );
  if (
    !fs.existsSync(robotsFile) ||
    Date.now() - fs.statSync(robotsFile).mtimeMs > 86400000
  )
    throw Error("Recent checked public robots rules are unavailable");
  robotsText = fs.readFileSync(robotsFile, "utf8");
  checkRobots([target]);
  const p = await ctx.newPage();
  current = { url: target, count: 0, number: 0 };
  await allowedAction();
  const navigation = await p.goto(target, {
    waitUntil: "load",
    timeout: 45000,
  });
  if (refusal || !navigation?.ok() || p.url() !== target)
    throw Error(refusal || "The ordinary category document did not open");
  await p.locator("main h1").waitFor({ timeout: 12000 });
  await verifyScreen(p);
  const before = (await getCards(p, 0)).length;
  const more = button(p);
  if (
    !before ||
    (await p
      .locator("input[type=password], [role=dialog]")
      .filter({ visible: true })
      .count()) ||
    !(await more.isVisible()) ||
    !(await more.isEnabled())
  )
    throw Error("The ordinary Load more button is not available");
  current.count = before;
  await allowedAction();
  const [response] = await Promise.all([
    p.waitForResponse(
      (r) =>
        new URL(r.url()).origin === home &&
        new URL(r.url()).pathname === requestPath &&
        ["xhr", "fetch"].includes(r.request().resourceType()),
      { timeout: 30000 },
    ),
    more.click({ timeout: 15000 }),
  ]);
  if (refusal || response.status() !== 200)
    throw Error(refusal || "Button HTTP " + response.status());
  await p.waitForFunction(
    (n) =>
      [...document.querySelectorAll('main a[href*="/meme/"]')].filter((a) =>
        a.querySelector("img"),
      ).length > n,
    before,
    { timeout: 18000 },
  );
  await verifyScreen(p);
  const after = (await getCards(p, 0)).length;
  report("probe-succeeded", {
    http_status: 200,
    source_path: requestPath,
    before,
    after,
    button_clicks: 1,
    note: "A fresh guest browser reopened the saved category URL. One ordinary Load more click rendered additional cards.",
  });
}
async function run() {
  const read = spawnSync(
    python,
    [path.join(sync, "category_pages.py"), "--replay-plan"],
    { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 },
  );
  if (read.status !== 0) throw Error(read.stderr);
  categoryPlan = JSON.parse(read.stdout);
  report("starting");
  const browser = await chromium.launch({
    executablePath:
      process.env.CHROME_EXECUTABLE ||
      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    headless: true,
  });
  try {
    const ctx = await browser.newContext({
      locale: "zh-CN",
      viewport: { width: 1408, height: 722 },
    });
    await ctx.route("**/*", (route) => {
      const req = route.request(),
        u = new URL(req.url()),
        h = req.headers();
      // Navigation prefetches for unrelated features and remote image binaries are outside this collection pass.
      if (
        req.resourceType() === "image" ||
        u.hostname === "gpic.code-nav.cn" ||
        u.searchParams.has("_rsc") ||
        h["next-router-prefetch"] ||
        h.purpose === "prefetch" ||
        /^\/(?:zh\/)?(?:generate|search|login|library|admin)(?:\/|$)/.test(
          u.pathname,
        )
      )
        return route.abort();
      return route.continue();
    });
    ctx.on("response", recordRefusal);
    if (isProbe) {
      await checkOneButton(ctx);
      return;
    }
    await allowedAction();
    const robotPage = await ctx.newPage();
    const robots = await robotPage.goto(home + "/robots.txt", {
      waitUntil: "domcontentloaded",
      timeout: 25000,
    });
    if (!robots?.ok() || refusal)
      throw Error(refusal || "Source robots unavailable");
    robotsText = await robots.text();
    fs.mkdirSync(path.join(sync, "visible/category-pages"), {
      recursive: true,
    });
    fs.writeFileSync(
      path.join(sync, "visible/category-pages/public-robots.txt"),
      robotsText,
    );
    await robotPage.close();
    checkRobots([home + "/memes", home + "/zh/memes"]);
    mappedCategories = await publicCategoryMap(ctx);
    let localFailures = 0;
    const issues = Object.entries(categoryPlan)
      .filter(([, p]) => p.unresolved_repetition)
      .map(([url, p]) => ({
        url,
        last_saved_page: p.page,
        last_saved_position: p.positions,
        reason: "Previously recorded identical consecutive source batches",
      }));
    for (const lang of ["zh", "en"]) {
      const links = await directories(ctx, lang);
      checkRobots(links);
      const active = links
        .filter(
          (url) =>
            !categoryPlan[url]?.terminal &&
            !categoryPlan[url]?.unresolved_repetition,
        )
        .map((url) => ({
          url,
          locale: lang,
          page: null,
          count: 0,
          number: 0,
          terminal: false,
        }));
      const primary = process.env.CATEGORY_RESUME_FIRST;
      if (primary)
        active.sort(
          (a, b) => Number(b.url === primary) - Number(a.url === primary),
        );
      for (
        let round = 0;
        active.some((s) => !s.terminal && !s.issue);
        round++
      ) {
        for (const s of active.filter((s) => !s.terminal && !s.issue)) {
          current = s;
          // A closed tab must replay the website's normal button. Complete one already
          // deep category before paying that cost for the next interrupted category.
          const target =
            primary && categoryPlan[s.url]?.page >= 5 ? Infinity : round + 3;
          if (!s.page && (categoryPlan[s.url]?.page || 0) >= target) continue;
          try {
            if (!s.page) await begin(ctx, s);
            while (s.number < target && !s.terminal) await moreCards(s);
            localFailures = 0;
          } catch (e) {
            if (
              refusal ||
              stopped ||
              /Human verification|Could not save observed cards|Target.*closed/i.test(
                e.message,
              )
            )
              throw e;
            s.issue = e.message.split("\n")[0];
            const issue = {
              url: s.url,
              observed_at: time(),
              last_saved_page: s.number,
              last_saved_position: s.count,
              reason: s.issue,
              receipt: s.lastReceipt || null,
            };
            issues.push(issue);
            const file = path.join(
              sync,
              "visible/category-pages",
              lang,
              "observations.ndjson",
            );
            fs.mkdirSync(path.dirname(file), { recursive: true });
            fs.appendFileSync(file, JSON.stringify(issue) + "\n");
            report("category-interrupted", issue);
            if (s.page && !s.page.isClosed()) await s.page.close();
            if (++localFailures >= 3)
              throw Error(
                "Three consecutive public category operations failed; see local observation log",
              );
          }
        }
      }
    }
    report(issues.length ? "partial" : "complete", {
      unresolved_categories: issues,
    });
    if (issues.length) process.exitCode = 2;
  } finally {
    await browser.close();
  }
}
process.on("SIGTERM", () => {
  stopped = true;
});
process.on("SIGINT", () => {
  stopped = true;
});
run().catch((e) => {
  report("paused", {
    reason: refusal || e.message,
    service: refusalDetails || null,
    last_saved_page: refusalDetails?.last_saved_page ?? current?.number ?? 0,
    last_saved_position:
      refusalDetails?.last_saved_position ?? current?.count ?? 0,
  });
  process.exitCode = 1;
});
