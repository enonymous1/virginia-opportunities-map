/* Where Work Pays in Virginia — map application.
 *
 * Consumes ONLY data/site_data.json + data/map_paths.json +
 * data/ghost_paths.json (optional) + data/road_paths.json
 * (lazy, interstate/U.S.-route orientation layer + zoom label
 * anchors) + data/oews_occupations.json
 * (lazy, occupation explorer), per the build contract. Metric
 * labels/breaks/definitions/counted-where/data-period come from site_data
 * metrics meta; the FALLBACK table below only fills gaps so a
 * missing field degrades instead of blanking the page. No
 * external requests beyond those files. EPI-derived values are
 * CC BY-NC-SA 4.0 (see data/NOTICE).
 */
(function () {
  "use strict";

  var VERSION = "20261212-15";
  /* heading/description render INSIDE the map card, under the
     static hero: switching perspective must not rewrite text
     above/outside the card the toggle lives in (2026-12-12). */
  var PERSPECTIVES = {
    workplace: {
      label: "Jobs located here",
      basis: "Place of work",
      heading: "Where the jobs are",
      description: "Jobs in each locality \u2014 how many, and " +
        "what they pay \u2014 counted where the job sits. A " +
        "commuter\u2019s job counts here, not at home."
    },
    residence: {
      label: "Workers who live here",
      basis: "Place of residence",
      heading: "Where the workers live",
      description: "Unemployment, earnings, and commuting for " +
        "people who live in each locality, counted where they " +
        "live, wherever they work."
    },
    area: {
      label: "Wider region",
      basis: "Wider region",
      heading: "The wider region",
      description: "Typical (median) pay, growth, and openings " +
        "for the wider region. Occupation pay is published by " +
        "region, not county."
    }
  };
  /* id -> [perspective, format, diverging, midpoint]. Labels and
     color breaks deliberately do NOT live here: they ship in
     site_data metrics meta, and a hand-maintained copy drifted
     from the data build. If the data omits them, the label falls
     back to the metric id and breaks to [] (one "all values" bin)
     rather than rescaling colors on stale breaks. */
  var FALLBACK = {
    weekly_wage: ["workplace", "currency_week", false, null],
    jobs_per_100: ["workplace", "number1", false, null],
    emp_growth_5yr: ["workplace", "pct_signed", true, 0],
    federal_share: ["workplace", "pct", false, null],
    pay_ratio_qcew: ["workplace", "ratio", true, 1],
    unemployment: ["residence", "pct", false, null],
    median_earnings: ["residence", "currency", false, null],
    lfpr: ["residence", "pct", false, null],
    ba_plus: ["residence", "pct", false, null],
    in_locality_share: ["residence", "pct", false, null],
    mean_commute: ["residence", "minutes", false, null],
    area_median_wage: ["area", "currency", false, null],
    proj_growth: ["area", "pct_signed", true, 0],
    openings_per_1000: ["area", "number1", false, null]
  };
  var METRIC_ORDER = Object.keys(FALLBACK);
  /* Ghost geometry draws on every layer for a consistent map
     frame; values exist only for these two metrics. */
  var GHOST_VALUE_METRICS = { weekly_wage: true, unemployment: true };

  var state = {
    data: null, bySlug: {}, paths: {}, markers: {}, ghostPaths: [],
    pathRows: [], viewBox: [960, 510],
    perspective: "workplace", metric: "weekly_wage",
    selected: null, compareA: null, compareB: null,
    areaSystem: "lwda", view: [0, 0, 960, 510],
    occupation: "15-1252", explorerSystem: "lwda",
    explorerMeasure: "median", occData: null, occLoading: false,
    roads: true, roadData: null, roadLoading: false,
    labelAnchors: {},
    explorerPaths: {}, explorerView: [0, 0, 960, 510]
  };

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/[&<>\"']/g, function (c) {
        return { "&": "&amp;", "<": "&lt;", ">": "&gt;",
                 '"': "&quot;", "'": "&#39;" }[c];
      });
  }
  function num(v) {
    return (v === null || v === undefined || v === "" ||
            isNaN(Number(v))) ? null : Number(v);
  }
  function get(obj, key) { return obj ? obj[key] : undefined; }
  function fmtInt(v) {
    v = num(v); return v === null ? "\u2014"
      : Math.round(v).toLocaleString("en-US");
  }
  function fmtMoney(v, step) {
    v = num(v); if (v === null) { return "\u2014"; }
    var r = Math.round(v / (step || 100)) * (step || 100);
    return (r < 0 ? "-$" : "$") + Math.abs(r).toLocaleString("en-US");
  }
  function fmtValue(v, format) {
    v = num(v); if (v === null) { return "not published"; }
    switch (format) {
      case "currency_week": return fmtMoney(v, 10) + "/week";
      case "currency": return fmtMoney(v, 100) + "/year";
      case "pct": return v.toFixed(1) + "%";
      case "pct_signed": return (v > 0 ? "+" : "") + v.toFixed(1) + "%";
      case "pp_signed": return (v > 0 ? "+" : "") + v.toFixed(1) + " points";
      case "ratio": return v.toFixed(2) + "\u00D7";
      case "minutes": return v.toFixed(1) + " min";
      case "number1": return v.toFixed(1);
      case "count": return fmtInt(v);
      default: return String(Math.round(v * 10) / 10);
    }
  }
  function fmtBreak(v, format) {
    /* Legend break labels: compact, no unit suffix repetition. */
    if (format === "currency_week" || format === "currency") {
      return v >= 10000 ? "$" + Math.round(v / 1000) + "k"
                       : "$" + Math.round(v).toLocaleString("en-US");
    }
    if (format === "count") {
      return Math.round(Number(v)).toLocaleString("en-US");
    }
    if (format === "ratio") { return Number(v).toFixed(2) + "\u00D7"; }
    if (format === "pct" || format === "pct_signed") {
      return (format === "pct_signed" && v > 0 ? "+" : "") +
        (Math.round(Number(v) * 10) / 10) + "%";
    }
    return String(Math.round(Number(v) * 10) / 10);
  }

  /* One glossary drives both the dotted term-buttons at point of
     use and the Definitions accordion list, so the two can never
     drift apart. gloss = one plain sentence for the popover;
     full = the longer accordion text (gloss when omitted).
     anchor = the accordion entry id the popover links to. */
  var GLOSSARY = {
    "covered-jobs": { term: "Covered jobs", anchor: "def-covered-jobs",
      gloss: "Jobs covered by unemployment insurance \u2014 nearly " +
        "all wage-and-salary jobs, but not most self-employment or " +
        "informal work.",
      full: "Jobs covered by unemployment insurance, counted at the " +
        "workplace (federal job count, QCEW). Excludes most " +
        "self-employment, informal work, and some agricultural and " +
        "domestic work. Federal civilian jobs are covered; " +
        "uniformed military jobs generally are not, and federal " +
        "contractors count under their private employer. Average " +
        "weekly pay is total covered payroll " +
        "divided by average covered jobs, divided by weeks \u2014 a " +
        "mean that includes part-time jobs and bonuses." },
    "mean": { term: "Mean (average)", anchor: "def-mean",
      gloss: "The average: total pay divided by jobs. A few high " +
        "earners pull it up, so it is not the typical job." },
    "median": { term: "Median (typical)", anchor: "def-median",
      gloss: "The middle worker: half earn more, half earn less." },
    "labor-force": { term: "Labor force", anchor: "def-labor-force",
      gloss: "Residents who are working or actively looking for " +
        "work \u2014 the \u201Cresident workers\u201D in jobs-per-100. " +
        "Retired people, students, and others not looking are not " +
        "in it." },
    "independent-city": { term: "Independent city",
      anchor: "def-independent-city",
      gloss: "A city that is not part of any county and runs its own " +
        "local government, like a county does." },
    "locality": { term: "Locality", anchor: "def-locality",
      gloss: "A county or an independent city \u2014 Virginia has " +
        "133 of them." },
    "lwda": { term: "LWDA \u2014 Local Workforce Development Area", anchor: "def-lwda",
      gloss: "Local Workforce Development Area \u2014 one of " +
        "Virginia\u2019s 14 workforce regions, grouping nearby " +
        "localities for job programs and planning.",
      full: "Local Workforce Development Areas are Virginia\u2019s 14 " +
        "workforce regions; metro/nonmetro areas are the federal " +
        "statistical areas (cross-state metros are shown as their " +
        "Virginia part where labeled). Each system covers all 133 " +
        "localities exactly once. Workforce-region occupation " +
        "figures are modeled by Virginia Works, not direct federal " +
        "estimates." },
    "metro-area": { term: "Metro / nonmetro area",
      anchor: "def-metro-area",
      gloss: "A metropolitan statistical area (a city plus its " +
        "commuting suburbs) as the federal government draws it; " +
        "nonmetro areas are the rural remainder." },
    "suppressed": { term: "Withheld / not published",
      anchor: "def-suppressed",
      gloss: "Withheld because publishing it could reveal one " +
        "employer\u2019s numbers, or because there are too few jobs " +
        "to report. It does not mean zero.",
      full: "Figures withheld for privacy (a dominant employer " +
        "could be identified) or too small to publish. Shown as " +
        "\u201Cwithheld (privacy)\u201D or \u201Cnot published,\u201D " +
        "never as zero, and kept off the color scales with their " +
        "own legend entry." },
    "margin-of-error": { term: "Margin of error (\u00B1)",
      anchor: "def-margin-of-error",
      gloss: "The survey\u2019s uncertainty range: the true value " +
        "is likely within this much of the estimate." },
    "seasonally-adjusted": { term: "Seasonally adjusted",
      anchor: "def-seasonally-adjusted",
      gloss: "Corrected for normal seasonal swings (summer jobs, " +
        "holiday hiring). County unemployment here is not corrected, " +
        "so compare with the same month a year ago, not last month." },
    "replacements": { term: "Replacements", anchor: "def-replacements",
      gloss: "Most job openings each year replace people who leave " +
        "an occupation (retire or switch fields); only some are " +
        "brand-new jobs from growth.",
      full: "Virginia Works long-term projections give job change " +
        "by occupation and workforce region. Openings combine " +
        "growth with replacements (workers leaving the occupation); " +
        "most openings are replacements. Openings are published in " +
        "downloadable form only for broad occupation groups and " +
        "top-growth/declining lists \u2014 where this site has no " +
        "published openings figure it says so instead of estimating " +
        "one." },
    "per-capita": { term: "Per-capita income", anchor: "def-per-capita",
      gloss: "Total income of everyone in the area divided by " +
        "population \u2014 an average per person, including " +
        "children and retirees." },
    "transfer-receipts": { term: "Transfer receipts",
      anchor: "def-transfer-receipts",
      gloss: "Income from government programs \u2014 Social " +
        "Security, Medicare, Medicaid, unemployment benefits, and " +
        "similar." },
    "percentile": { term: "Percentile", anchor: "def-percentile",
      gloss: "The middle half of workers runs from the 25th to the " +
        "75th percentile: a quarter earn less than the first number, " +
        "a quarter earn more than the second." },
    "epi-budget": { term: "EPI \u2014 Economic Policy Institute one-adult budget",
      anchor: "def-epi-budget",
      gloss: "What one adult needs to earn in this locality for a " +
        "modest but adequate living \u2014 housing, food, transport, " +
        "health care, taxes; no savings, no childcare. From the " +
        "Economic Policy Institute, a research group that prices " +
        "this basic family budget for each locality.",
      full: "Two ratios against the EPI one-adult budget for the " +
        "locality: average (mean) yearly pay per job located there, " +
        "and typical (median) yearly pay in the named surrounding " +
        "region. 1.00\u00D7 means pay exactly equals the budget; " +
        "0.79\u00D7 means pay covers 79% of it. The two ratios are " +
        "never blended. See \u201CWhy the pay numbers disagree.\u201D" },
    "jobs-per-100": { term: "Jobs here per 100 resident workers",
      anchor: "def-jobs-per-100",
      gloss: "Covered jobs located here for every 100 resident " +
        "workers (residents working or actively looking for work). " +
        "48 means 48 jobs here per 100 resident workers; 100 is " +
        "the balance point.",
      full: "Covered jobs located in the locality divided by the " +
        "resident labor force (residents working or actively " +
        "looking for work; yearly average), times 100. Above 100 " +
        "means more covered jobs here than resident workers (net " +
        "in-commuting, a job center); well below 100 means most " +
        "residents work elsewhere (a bedroom locality). The job " +
        "count is covered jobs, not all jobs: most self-employment " +
        "and military jobs are excluded." },
    "qcew": { term: "QCEW \u2014 Quarterly Census of Employment and Wages",
      anchor: "def-qcew",
      gloss: "The federal job count: jobs covered by unemployment " +
        "insurance, from employer tax records \u2014 the source " +
        "for jobs and average pay where the job sits." },
    "laus": { term: "LAUS \u2014 Local Area Unemployment Statistics",
      anchor: "def-laus",
      gloss: "The federal-state resident unemployment program that " +
        "estimates each locality\u2019s labor force and " +
        "unemployment rate for people who live there.",
      full: "Share of the resident labor force without a job and " +
        "looking, by place of residence. County figures are not " +
        "seasonally adjusted, so the headline is the yearly average " +
        "and the change from a year ago; the latest month is an " +
        "early estimate that will be revised. A missing month is " +
        "shown as a gap, never filled in." },
    "oews": { term: "OEWS \u2014 Occupational Employment and Wage Statistics",
      anchor: "def-oews",
      gloss: "The federal pay-by-occupation survey; published " +
        "for regions, not individual counties." },
    "acs": { term: "ACS \u2014 American Community Survey", anchor: "def-acs",
      gloss: "The Census Bureau\u2019s ongoing survey of residents " +
        "\u2014 earnings, education, commuting \u2014 combined " +
        "over five years for small places.",
      full: "American Community Survey 5-year estimates for " +
        "residents, combined over five years and shown with margins " +
        "of error (\u00B1). Small localities carry wide margins; a " +
        "rank built on a noisy estimate is flagged, not hidden. " +
        "Survey unemployment (ACS) asks about one survey week and " +
        "is never mixed into the resident unemployment series " +
        "(LAUS)." },
    "lodes": { term: "LODES \u2014 Census job flows (Longitudinal Employer-Household Dynamics Origin-Destination Employment Statistics)",
      anchor: "def-lodes",
      gloss: "Census job-flow data built from unemployment-" +
        "insurance records, showing where residents work and where " +
        "local workers live.",
      full: "Census job flows: jobs, not people; self-employment " +
        "excluded. Shares are out of all resident job-holders. The " +
        "high-pay job gap is the resident high-pay share minus the " +
        "workplace high-pay share, in percentage points \u2014 " +
        "positive when residents hold higher-paying jobs than the " +
        "locality hosts. The top pay tier is jobs paying more than " +
        "$3,333 a month; that cutoff is fixed in dollars, so " +
        "compare tiers within a year, not across years." },
    "bea": { term: "BEA \u2014 Bureau of Economic Analysis", anchor: "def-bea",
      gloss: "The federal Bureau of Economic Analysis publishes " +
        "income for 105 areas, so some neighboring localities are " +
        "combined and reported together \u2014 never split apart " +
        "here.",
      full: "Bureau of Economic Analysis income figures are " +
        "published for 105 areas (82 standalone localities plus 23 " +
        "combined areas covering the other 51), not 133 localities, " +
        "so the panel always names the combined area (for example " +
        "a county plus its independent city) and never draws them " +
        "as a 133-locality layer." },
    "bls": { term: "BLS \u2014 Bureau of Labor Statistics", anchor: "def-bls",
      gloss: "The U.S. Bureau of Labor Statistics, the federal " +
        "agency behind most job and pay numbers here." },
    "fips": { term: "FIPS \u2014 Federal Information Processing Standards code",
      anchor: "def-fips",
      gloss: "The federal ID number for a county or city " +
        "(Virginia\u2019s all start with 51)." },
    "cbp": { term: "CBP \u2014 County Business Patterns", anchor: "def-cbp",
      gloss: "The Census Bureau\u2019s count of workplaces by size " +
        "class, used here only as panel context for how concentrated " +
        "local employment is." },
    "warn": { term: "WARN \u2014 Worker Adjustment and Retraining Notification",
      anchor: "def-warn",
      gloss: "Federal law requiring large employers to give advance " +
        "notice of mass layoffs and plant closings; Virginia Works " +
        "publishes the notices. This site links out to them rather " +
        "than republishing counts." }
  };
  var GLOSSARY_ORDER = ["covered-jobs", "mean", "median",
    "labor-force", "independent-city", "locality", "lwda",
    "metro-area", "suppressed", "margin-of-error",
    "seasonally-adjusted", "replacements", "per-capita",
    "transfer-receipts", "percentile", "epi-budget",
    "jobs-per-100", "qcew", "laus", "oews", "acs", "lodes", "bea",
    "bls", "fips", "cbp", "warn"];
  /* Dotted term-button markup for JS-rendered text. The label is
     escaped here; callers pass plain text, never HTML. */
  function termButton(key, label) {
    if (!GLOSSARY[key]) { return esc(label); }
    return '<button type="button" class="term" data-term="' +
      esc(key) + '" aria-expanded="false">' + esc(label) + "</button>";
  }
  function renderGlossary() {
    var list = $("glossary-list");
    if (!list) { return; }
    list.innerHTML = GLOSSARY_ORDER.map(function (key) {
      var entry = GLOSSARY[key];
      return '<dt id="' + esc(entry.anchor) + '">' + esc(entry.term) +
        "</dt><dd>" + esc(entry.full || entry.gloss) + "</dd>";
    }).join("");
  }
  /* One shared popover for every term-button: click/tap/Enter/
     Space pins it open; hover/focus shows it after a short delay
     as an enhancement only. Esc closes and returns focus;
     click-away closes; only one open at a time. */
  var termPopover = null, termOpenBtn = null, termPinned = false,
      termTimer = null;
  function closeTermPopover(returnFocus) {
    if (termTimer) { clearTimeout(termTimer); termTimer = null; }
    if (termOpenBtn) {
      termOpenBtn.setAttribute("aria-expanded", "false");
      termOpenBtn.removeAttribute("aria-describedby");
      if (returnFocus) { termOpenBtn.focus(); }
    }
    termOpenBtn = null; termPinned = false;
    if (termPopover) { termPopover.hidden = true; }
  }
  function positionTermPopover() {
    if (!termPopover || !termOpenBtn || termPopover.hidden) { return; }
    if (window.innerWidth < 480) {
      /* Full-width sheet above the bottom edge: never clipped. */
      termPopover.style.left = ""; termPopover.style.top = "";
      return;
    }
    var rect = termOpenBtn.getBoundingClientRect();
    var width = Math.min(320, window.innerWidth - 16);
    termPopover.style.width = width + "px";
    var left = Math.max(8, Math.min(rect.left,
      window.innerWidth - width - 8));
    termPopover.style.left = (left + window.scrollX) + "px";
    termPopover.style.top =
      (rect.bottom + window.scrollY + 6) + "px";
  }
  function openTermPopover(btn, pinned) {
    var entry = GLOSSARY[btn.dataset.term];
    if (!entry || !termPopover) { return; }
    if (termOpenBtn && termOpenBtn !== btn) {
      termOpenBtn.setAttribute("aria-expanded", "false");
      termOpenBtn.removeAttribute("aria-describedby");
    }
    termOpenBtn = btn; termPinned = !!pinned;
    termPopover.innerHTML =
      '<button type="button" class="term-popover-close" ' +
      'aria-label="Close definition">&times;</button>' +
      "<strong>" + esc(entry.term) + "</strong><p>" +
      esc(entry.gloss) + '</p><a href="#' + esc(entry.anchor) +
      '">Full definition</a>';
    termPopover.hidden = false;
    btn.setAttribute("aria-expanded", "true");
    btn.setAttribute("aria-describedby", "term-popover");
    positionTermPopover();
  }
  function setupGlossary() {
    renderGlossary();
    termPopover = document.createElement("div");
    termPopover.id = "term-popover";
    termPopover.className = "term-popover";
    termPopover.setAttribute("role", "note");
    termPopover.hidden = true;
    document.body.appendChild(termPopover);
    document.addEventListener("click", function (e) {
      var btn = e.target.closest ? e.target.closest(".term") : null;
      if (btn) {
        if (termOpenBtn === btn && termPinned) {
          closeTermPopover(false);
        } else { openTermPopover(btn, true); }
        return;
      }
      if (termPopover.contains(e.target)) {
        var link = e.target.closest ? e.target.closest("a") : null;
        var closer = e.target.closest
          ? e.target.closest(".term-popover-close") : null;
        if (closer) { closeTermPopover(true); return; }
        if (link) {
          var target = document.getElementById(
            link.getAttribute("href").slice(1));
          var details = $("definitions");
          closeTermPopover(false);
          if (details) { details.open = true; }
          if (target) {
            target.scrollIntoView();
            target.setAttribute("tabindex", "-1");
            target.focus({ preventScroll: true });
          }
          e.preventDefault();
        }
        return;
      }
      if (termOpenBtn) { closeTermPopover(false); }
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && termOpenBtn) {
        closeTermPopover(true);
      }
    });
    /* Hover/focus enhancement: delayed show, never the only path,
       and never overrides a pinned popover. */
    document.addEventListener("mouseover", function (e) {
      var btn = e.target.closest ? e.target.closest(".term") : null;
      if (!btn || termPinned) { return; }
      if (termTimer) { clearTimeout(termTimer); }
      termTimer = setTimeout(function () {
        if (!termPinned) { openTermPopover(btn, false); }
      }, 350);
    });
    document.addEventListener("mouseout", function (e) {
      var btn = e.target.closest ? e.target.closest(".term") : null;
      if (!btn || termPinned) { return; }
      if (termTimer) { clearTimeout(termTimer); termTimer = null; }
      if (termOpenBtn === btn &&
          !(e.relatedTarget && termPopover.contains(e.relatedTarget))) {
        closeTermPopover(false);
      }
    });
    document.addEventListener("focusin", function (e) {
      var btn = e.target.closest ? e.target.closest(".term") : null;
      if (!btn || termPinned) { return; }
      if (termTimer) { clearTimeout(termTimer); }
      termTimer = setTimeout(function () {
        if (!termPinned && document.activeElement === btn) {
          openTermPopover(btn, false);
        }
      }, 350);
    });
    document.addEventListener("focusout", function (e) {
      var btn = e.target.closest ? e.target.closest(".term") : null;
      if (!btn || termPinned) { return; }
      if (termTimer) { clearTimeout(termTimer); termTimer = null; }
      if (termOpenBtn === btn &&
          !(e.relatedTarget && termPopover.contains(e.relatedTarget))) {
        closeTermPopover(false);
      }
    });
    window.addEventListener("resize", positionTermPopover);
    window.addEventListener("scroll", positionTermPopover,
      { passive: true });
  }

  function normalizePerspective(p, id) {
    if (p) {
      var s = String(p).toLowerCase();
      if (s.indexOf("work") !== -1 || s.indexOf("job") !== -1) { return "workplace"; }
      if (s.indexOf("resid") !== -1 || s.indexOf("live") !== -1) { return "residence"; }
      if (s.indexOf("area") !== -1 || s.indexOf("labor") !== -1) { return "area"; }
    }
    return FALLBACK[id] ? FALLBACK[id][0] : "workplace";
  }
  function metricMeta(id) {
    var raw = (state.data && state.data.metrics &&
               state.data.metrics[id]) || {};
    var fb = FALLBACK[id] || ["workplace", "number1", false, null];
    var breaks = (raw.breaks && raw.breaks.length)
      ? raw.breaks.map(Number).filter(function (b) { return !isNaN(b); })
      : [];
    breaks.sort(function (a, b) { return a - b; });
    return {
      id: id,
      label: raw.label || id,
      perspective: normalizePerspective(raw.perspective, id),
      unit: raw.unit || "",
      format: raw.format || fb[1],
      breaks: breaks,
      definition: raw.definition || "",
      basis: raw.basis || PERSPECTIVES[normalizePerspective(raw.perspective, id)].basis,
      period: raw.vintage || "",
      diverging: raw.diverging !== undefined ? !!raw.diverging : fb[2],
      midpoint: raw.midpoint !== undefined && raw.midpoint !== null
        ? Number(raw.midpoint) : fb[3]
    };
  }
  function metricsFor(perspective) {
    var ids = METRIC_ORDER.filter(function (id) {
      return metricMeta(id).perspective === perspective;
    });
    /* Honor any extra metric ids the data build ships. */
    if (state.data && state.data.metrics) {
      Object.keys(state.data.metrics).forEach(function (id) {
        if (ids.indexOf(id) === -1 &&
            metricMeta(id).perspective === perspective) { ids.push(id); }
      });
    }
    return ids;
  }
  function binIndex(v, breaks) {
    if (num(v) === null) { return -1; }
    var i = 0;
    while (i < breaks.length && v >= breaks[i]) { i += 1; }
    return i;
  }
  function rampVar(meta, bin, nBins) {
    if (bin < 0) { return "var(--nodata)"; }
    var idx = nBins <= 1 ? 4
      : Math.round(bin / (nBins - 1) * 6) + 1;
    return "var(--" + (meta.diverging ? "div-" : "ramp-") + idx + ")";
  }
  function areaOf(loc, system) {
    if (!loc) { return null; }
    var ref = system === "msa" ? loc.msa : loc.lwda;
    if (!ref || ref.id === undefined) { return null; }
    var list = (state.data.areas &&
                state.data.areas[system]) || [];
    for (var i = 0; i < list.length; i += 1) {
      if (String(list[i].id) === String(ref.id)) { return list[i]; }
    }
    return { id: ref.id, name: ref.name, va_part: ref.va_part,
             member_slugs: [] };
  }
  function areaSystemForMetric() {
    /* Projections/openings exist only on the LWDA scheme; the
       median-wage layer follows the toggle. Never relabel an
       LWDA figure as an MSA figure. */
    return state.metric === "area_median_wage"
      ? state.areaSystem : "lwda";
  }
  function currentValue(loc) {
    if (!loc) { return null; }
    if (state.metric === "area_median_wage") {
      var area = areaOf(loc, state.areaSystem);
      if (area && num(area.median_wage) !== null) {
        return num(area.median_wage);
      }
    }
    return num(get(loc.metrics, state.metric));
  }
  function valueLabel(loc) {
    var meta = metricMeta(state.metric);
    var v = currentValue(loc);
    var where = "";
    if (state.perspective === "area") {
      var area = areaOf(loc, areaSystemForMetric());
      where = area ? ", " + area.name : "";
    }
    return loc.name + where + ": " + fmtValue(v, meta.format) +
      " (" + meta.basis +
      (meta.period ? ", " + meta.period : "") + ")";
  }

  /* ---------- Zoom-tier orientation labels ----------
   * State view: no locality names. Mid zoom: names where they
   * fit. Deep zoom: name + current metric value (area metrics
   * omit the value -- an area figure under a locality name
   * would read as the locality's own). Pure helpers exported
   * for the Node guard tests. */
  function labelTier(viewWidth) {
    if (viewWidth > 560) return "state";
    if (viewWidth > 300) return "mid";
    return "deep";
  }

  function shortLocalityName(name) {
    return name.replace(/ County$/, " Co.").replace(/ City$/, " city");
  }

  /* Greedy collision placement: candidates carry x/y anchor,
   * w/h box (viewBox units), priority, and optional force
   * (selected/compare always label). Returns placed candidates
   * in priority order; boxes may not overlap (pad included in
   * w/h by the caller). */
  function selectLabels(candidates, view) {
    var sorted = candidates.slice().sort(function (a, b) {
      if (!!a.force !== !!b.force) return a.force ? -1 : 1;
      return b.priority - a.priority;
    });
    var placed = [];
    sorted.forEach(function (cand) {
      var left = cand.x - cand.w / 2, right = cand.x + cand.w / 2;
      var top = cand.y - cand.h / 2, bottom = cand.y + cand.h / 2;
      if (right < view[0] || left > view[0] + view[2] ||
          bottom < view[1] || top > view[1] + view[3]) return;
      var collides = placed.some(function (other) {
        return left < other.x + other.w / 2 && right > other.x - other.w / 2 &&
          top < other.y + other.h / 2 && bottom > other.y - other.h / 2;
      });
      if (!collides) placed.push(cand);
    });
    return placed;
  }
  function rankFlagged(entry, loc, id) {
    function truthy(v) {
      if (v === true) { return true; }
      if (typeof v === "number") { return v > 0; }
      if (typeof v === "string") {
        var t = v.trim().toLowerCase();
        return t !== "" && t !== "false" && t !== "none" && t !== "0";
      }
      return false;
    }
    if (entry && typeof entry === "object") {
      var keys = ["rank_flag", "flag", "flagged", "noisy", "noise",
                  "noise_flag", "rank_noisy"];
      for (var i = 0; i < keys.length; i += 1) {
        if (truthy(entry[keys[i]])) { return true; }
      }
    }
    var side = (loc && (loc.rank_flags || loc.rank_flag)) || null;
    return !!(side && truthy(side[id]));
  }
  function rankText(loc, id) {
    var entry = loc && loc.ranks ? loc.ranks[id] : null;
    if (id === "area_median_wage" && state.areaSystem === "msa" &&
        entry && typeof entry === "object" && entry.msa) {
      entry = entry.msa;
    }
    var isObject = !!(entry && typeof entry === "object");
    var rank = isObject
      ? num(entry.rank !== undefined ? entry.rank : entry.value)
      : num(entry);
    if (rank === null) { return ""; }
    var meta = metricMeta(id);
    var total = null;
    if (isObject) {
      total = num(entry.rank_total !== undefined ? entry.rank_total
        : entry.total !== undefined ? entry.total
        : entry.rank_of !== undefined ? entry.rank_of : entry.of);
    }
    if (total === null && loc.rank_totals) {
      total = num(loc.rank_totals[id]);
    }
    var areaMetric = meta.perspective === "area";
    if (total === null && areaMetric && isObject) {
      /* New-shape area rank without an explicit total: rank among
         the areas of the system this metric is drawn on (14 LWDA
         / 15 BLS), never among the 133 localities. */
      var system = id === "area_median_wage" ? state.areaSystem : "lwda";
      var areas = (state.data.areas && state.data.areas[system]) || [];
      total = areas.length || null;
    }
    if (total === null) {
      total = state.data ? state.data.localities.length : 133;
    }
    var unit = areaMetric && total !== (state.data
      ? state.data.localities.length : 133) ? " areas" : "";
    var text = "rank " + rank + " of " + total + unit;
    if (total > 1 && rank <= total) {
      var pct = Math.round((1 - (rank - 1) / (total - 1)) * 100);
      text += " (" + pct + "th percentile)";
    }
    if (rankFlagged(entry, loc, id)) {
      text += " \u2014 rank flagged (noisy estimate)";
    }
    return text;
  }

  function syncUrl() {
    var p = new URLSearchParams();
    if (state.selected) { p.set("locality", state.selected); }
    if (state.perspective !== "workplace") {
      p.set("perspective", state.perspective);
    }
    if (state.metric !== "weekly_wage") { p.set("metric", state.metric); }
    /* Always encode the comparison, including an explicit "none"
       on either side, so clearing a side survives reload instead
       of falling back to the Spotsylvania/Arlington defaults
       (which apply only when the param is absent entirely). */
    p.set("compare", (state.compareA || "none") + "," +
      (state.compareB || "none"));
    if (state.occupation && state.occupation !== "15-1252") {
      p.set("occupation", state.occupation);
    }
    /* Main-map and explorer area systems are independent. The
       explorer value is written explicitly whenever the main one
       is, so init can tell a new decoupled link from a legacy
       link where area-system meant both. */
    if (state.areaSystem !== "lwda") {
      p.set("area-system", state.areaSystem);
    }
    if (state.explorerSystem !== "lwda" ||
        state.areaSystem !== "lwda") {
      p.set("explorer-system", state.explorerSystem);
    }
    if (!state.roads) { p.set("roads", "0"); }
    var q = p.toString();
    /* Preserve the section hash: replacing it away left the URL
       naming no section while the nav pill highlighted one. */
    history.replaceState(null, "",
      (q ? "?" + q : location.pathname) + location.hash);
  }

  /* Pressed states for both area-system toggles (+ explorer
     measure), synced wherever any of them is rendered so a
     decoupled toggle never shows the other control's state. */
  function syncAreaToggles() {
    document.querySelectorAll("[data-area-system]").forEach(function (b) {
      b.setAttribute("aria-pressed",
        b.dataset.areaSystem === state.areaSystem ? "true" : "false");
      b.disabled = state.metric !== "area_median_wage";
    });
    document.querySelectorAll("[data-explorer-system]")
      .forEach(function (b) {
        b.setAttribute("aria-pressed",
          b.dataset.explorerSystem === state.explorerSystem
            ? "true" : "false");
      });
    document.querySelectorAll("[data-explorer-measure]")
      .forEach(function (b) {
        b.setAttribute("aria-pressed",
          b.dataset.explorerMeasure === state.explorerMeasure
            ? "true" : "false");
      });
  }

  function renderLegend() {
    var meta = metricMeta(state.metric);
    var breaks = meta.breaks, nBins = breaks.length + 1;
    var counts = [], missing = 0;
    if (state.perspective === "area") {
      /* Area layers repeat one value across every member locality.
         Legend counts must count distinct areas, not colored paths:
         e.g. 100 localities in a wage bin may be only a few LWDAs. */
      var system = areaSystemForMetric();
      var areas = (state.data.areas && state.data.areas[system]) || [];
      areas.forEach(function (area) {
        var value = state.metric === "area_median_wage"
          ? area.median_wage
          : state.metric === "proj_growth"
            ? area.proj_growth_pct
            : area.openings_per_1000;
        var b = binIndex(value, breaks);
        if (b < 0) { missing += 1; } else { counts[b] = (counts[b] || 0) + 1; }
      });
    } else {
      state.data.localities.forEach(function (loc) {
        var b = binIndex(currentValue(loc), breaks);
        if (b < 0) { missing += 1; } else { counts[b] = (counts[b] || 0) + 1; }
      });
    }
    function countUnit(n) {
      return state.perspective === "area"
        ? (n === 1 ? " area" : " areas") : "";
    }
    function binOf(slug) {
      var loc = slug && state.bySlug[slug];
      return loc ? binIndex(currentValue(loc), breaks) : -1;
    }
    var selBin = binOf(state.selected);
    var cmpBins = [binOf(state.compareA), binOf(state.compareB)];
    var labels = [], html = "";
    for (var i = 0; i < nBins; i += 1) {
      var label;
      if (!breaks.length) { label = "all values"; }
      else if (i === 0) { label = "<" + fmtBreak(breaks[0], meta.format); }
      else if (i === breaks.length) {
        label = fmtBreak(breaks[i - 1], meta.format) + "+";
      } else {
        label = fmtBreak(breaks[i - 1], meta.format) + "\u2013" +
          fmtBreak(breaks[i], meta.format);
      }
      if (meta.diverging && meta.midpoint !== null &&
          breaks.indexOf(meta.midpoint) !== -1 && i > 0 &&
          breaks[i - 1] === meta.midpoint) {
        label += " (above " + fmtBreak(meta.midpoint, meta.format) + ")";
      }
      labels.push(label);
      var cls = "legend-item", tags = "";
      if (i === cmpBins[0] || i === cmpBins[1]) {
        cls += " legend-compare";
        if (i === cmpBins[0]) { tags += '<span class="legend-tag">Compare A</span>'; }
        if (i === cmpBins[1]) { tags += '<span class="legend-tag">Compare B</span>'; }
      }
      if (i === selBin) {
        cls += " legend-selected";
        tags += '<span class="legend-tag legend-tag-selected">Selected</span>';
      }
      html += '<span class="' + cls + '" data-bin="' + i + '">' +
        '<span class="swatch" aria-hidden="true" style="background:' +
        rampVar(meta, i, nBins) + '"></span>' + esc(label) +
        " (" + (counts[i] || 0) + countUnit(counts[i] || 0) + ")" +
        tags + "</span>";
    }
    if (missing) {
      html += '<span class="legend-item"><span class="swatch nodata-swatch" ' +
        'aria-hidden="true"></span>not published (' + missing +
        countUnit(missing) + ")</span>";
    }
    if (state.ghostPaths.length) {
      html += '<span class="legend-item"><span class="swatch ghost-swatch" ' +
        'aria-hidden="true"></span>outside Virginia</span>';
    }
    if (state.roads) {
      html += '<span class="legend-item"><span class="road-swatch" ' +
        'aria-hidden="true"></span>interstates</span>';
    }
    var legend = $("legend");
    legend.innerHTML = html;
    var notes = [];
    if (selBin >= 0) {
      notes.push(state.bySlug[state.selected].name + " falls in the " +
        labels[selBin] + " range");
    }
    [[state.compareA, cmpBins[0], "Compare A"],
     [state.compareB, cmpBins[1], "Compare B"]].forEach(function (c) {
      if (c[1] >= 0 && state.bySlug[c[0]]) {
        notes.push(c[2] + " (" + state.bySlug[c[0]].name +
          ") falls in the " + labels[c[1]] + " range");
      }
    });
    legend.setAttribute("aria-label", "Map legend: " + meta.label +
      (notes.length ? ". " + notes.join(". ") + "." : ""));
  }

  /* Counter-scaling: label/shield sizes are specified in screen
   * pixels and converted to viewBox units, so zooming reveals
   * more labels instead of inflating the ones already shown. */
  function mapUnitsPerPx() {
    var svg = $("va-map");
    var width = svg && svg.clientWidth ? svg.clientWidth : 1050;
    return state.view[2] / width;
  }

  function renderOrientation() {
    var tier = labelTier(state.view[2]);
    var upp = mapUnitsPerPx();
    var svg = $("va-map");
    var narrow = svg && svg.clientWidth && svg.clientWidth < 560;
    /* Roads + shields visibility by tier. */
    var roadsLayer = $("road-layer");
    if (roadsLayer) {
      roadsLayer.style.display = state.roads && state.roadData ? "" : "none";
      var usLayer = $("us-road-layer");
      if (usLayer) { usLayer.style.display = tier === "deep" ? "" : "none"; }
    }
    var shieldLayer = $("shield-layer");
    if (shieldLayer) {
      shieldLayer.innerHTML = "";
      if (state.roads && state.roadData) {
        var maxTier = tier === "state" ? 1 : tier === "mid" ? 2 : 3;
        var ns = "http://www.w3.org/2000/svg";
        var shieldScale = (narrow ? 0.82 : 1) * upp;
        state.roadData.shields.forEach(function (shield) {
          var route = shield[0], x = shield[1], y = shield[2], sTier = shield[3];
          if (sTier > maxTier) { return; }
          if (x < state.view[0] || x > state.view[0] + state.view[2] ||
              y < state.view[1] || y > state.view[1] + state.view[3]) { return; }
          var g = document.createElementNS(ns, "g");
          g.setAttribute("class", "road-shield");
          g.setAttribute("data-route", route);
          g.setAttribute("transform",
            "translate(" + x + " " + y + ") scale(" + shieldScale.toFixed(3) + ")");
          var w = route.length > 2 ? 34 : 28;
          var rect = document.createElementNS(ns, "rect");
          rect.setAttribute("x", -w / 2); rect.setAttribute("y", -9);
          rect.setAttribute("width", w); rect.setAttribute("height", 18);
          rect.setAttribute("rx", 5);
          g.appendChild(rect);
          var text = document.createElementNS(ns, "text");
          text.setAttribute("y", 3.5);
          text.textContent = "I-" + route;
          g.appendChild(text);
          shieldLayer.appendChild(g);
        });
      }
    }
    /* Locality labels: names at mid zoom, name + value at deep
     * zoom (value omitted for area metrics). Collision-checked
     * greedy placement, larger localities and independent
     * cities first; selected/compare always label. */
    var labelLayer = $("locality-labels");
    if (!labelLayer) { return; }
    labelLayer.innerHTML = "";
    if (tier === "state" || !state.roadData) { return; }
    var meta = metricMeta(state.metric);
    var showValue = tier === "deep" && state.perspective !== "area";
    var namePx = narrow ? 9.5 : 11;
    var valuePx = narrow ? 8.5 : 10;
    var nameUnits = namePx * upp, valueUnits = valuePx * upp;
    var candidates = [];
    state.data.localities.forEach(function (loc) {
      var anchor = state.labelAnchors[loc.slug];
      if (!anchor) { return; }
      var name = shortLocalityName(loc.name);
      var value = showValue ? fmtValue(currentValue(loc), meta.format) : "";
      var w = Math.max(name.length * 0.58 * nameUnits,
        value.length * 0.55 * valueUnits) + 5 * upp;
      var h = (value ? nameUnits + valueUnits + 4 * upp : nameUnits + 4 * upp);
      var bbox = state.bboxes && state.bboxes[loc.slug];
      var area = bbox ? (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) : 0;
      var scale = Math.max(
        num(get(loc.metrics, "employment")) || 0,
        num(get(loc.metrics, "labor_force")) || 0);
      candidates.push({
        slug: loc.slug, name: name, value: value,
        x: anchor[0], y: anchor[1], w: w, h: h,
        force: loc.slug === state.selected ||
          loc.slug === state.compareA || loc.slug === state.compareB,
        priority: Math.log10(scale + 1) * 100 + Math.sqrt(area) * 2 +
          (loc.type === "city" ? 80 : 0)
      });
    });
    var ns2 = "http://www.w3.org/2000/svg";
    selectLabels(candidates, state.view).forEach(function (cand) {
      var g = document.createElementNS(ns2, "g");
      g.setAttribute("class", "locality-label");
      g.setAttribute("data-slug", cand.slug);
      var nameText = document.createElementNS(ns2, "text");
      nameText.setAttribute("class", "locality-label-name");
      nameText.setAttribute("x", cand.x.toFixed(1));
      nameText.setAttribute("y",
        (cand.y + (cand.value ? -1 * upp : nameUnits * 0.36)).toFixed(1));
      nameText.setAttribute("font-size", nameUnits.toFixed(2));
      nameText.style.strokeWidth = (nameUnits * 0.3).toFixed(2) + "px";
      nameText.textContent = cand.name;
      g.appendChild(nameText);
      if (cand.value) {
        var valueText = document.createElementNS(ns2, "text");
        valueText.setAttribute("class", "locality-label-value");
        valueText.setAttribute("x", cand.x.toFixed(1));
        valueText.setAttribute("y", (cand.y + valueUnits + 2 * upp).toFixed(1));
        valueText.setAttribute("font-size", valueUnits.toFixed(2));
        valueText.style.strokeWidth = (valueUnits * 0.3).toFixed(2) + "px";
        valueText.textContent = cand.value;
        g.appendChild(valueText);
      }
      labelLayer.appendChild(g);
    });
  }

  function syncRoadsToggle() {
    var button = $("roads-toggle");
    if (button) {
      button.setAttribute("aria-pressed", state.roads ? "true" : "false");
    }
    var caption = $("roads-caption");
    if (caption) {
      caption.textContent = state.roads
        ? "Interstates shown for orientation; zoom in for locality " +
          "names and U.S. routes."
        : "Interstates hidden; zoom in for locality names.";
    }
  }

  function renderAreaLabels() {
    var layer = $("area-labels");
    if (!layer) { return; }
    layer.innerHTML = "";
    if (state.perspective !== "area") { return; }
    /* Deep zoom labels localities instead; area names would
       duplicate and clutter. */
    if (labelTier(state.view[2]) === "deep") { return; }
    var system = areaSystemForMetric();
    var list = (state.data.areas && state.data.areas[system]) || [];
    var ns = "http://www.w3.org/2000/svg";
    list.forEach(function (area) {
      var pts = (area.member_slugs || []).map(function (slug) {
        return state.bboxes && state.bboxes[slug];
      }).filter(Boolean);
      if (!pts.length) { return; }
      var x = 0, y = 0;
      pts.forEach(function (b) {
        x += (b[0] + b[2]) / 2; y += (b[1] + b[3]) / 2;
      });
      var t = document.createElementNS(ns, "text");
      t.setAttribute("x", (x / pts.length).toFixed(1));
      t.setAttribute("y", (y / pts.length).toFixed(1));
      t.setAttribute("class", "area-label");
      var svg = $("va-map");
      var narrow = svg && svg.clientWidth && svg.clientWidth < 560;
      var areaUnits = (narrow ? 7.5 : 10) * mapUnitsPerPx();
      t.setAttribute("font-size", areaUnits.toFixed(2));
      t.style.strokeWidth = (areaUnits * 0.3).toFixed(2) + "px";
      t.textContent = shortAreaName(area.name);
      layer.appendChild(t);
    });
  }
  function shortAreaName(name) {
    return String(name || "")
      .replace(/\s+LWDA\s*[IVX0-9]*$/i, "")
      .replace(/\s+Local Workforce Development Area.*$/i, "")
      .replace(/, VA.*$/, "")
      .trim();
  }

  function paintMap() {
    var meta = metricMeta(state.metric);
    var nBins = meta.breaks.length + 1;
    var showGhost = state.ghostPaths.length > 0;
    state.ghostPaths.forEach(function (p) {
      p.style.display = showGhost ? "" : "none";
      if (showGhost && state.ghostLabelFn) {
        p.setAttribute("aria-label", state.ghostLabelFn(p));
      }
    });
    state.data.localities.forEach(function (loc) {
      var path = state.paths[loc.slug];
      if (!path) { return; }
      var v = currentValue(loc);
      var fill = rampVar(meta, binIndex(v, meta.breaks), nBins);
      path.setAttribute("fill", fill);
      path.setAttribute("aria-label", valueLabel(loc));
      path.classList.toggle("selected", loc.slug === state.selected);
      var marker = state.markers[loc.slug];
      if (marker) {
        marker.setAttribute("fill", fill);
        marker.classList.toggle("selected", loc.slug === state.selected);
      }
    });
    renderAreaLabels();
    renderOrientation();
    renderLegend();
    /* Counted-where / gloss / source line above the map. Plain
       bold label, never a pill: the old bordered tag looked like
       a button and was not one (2026-12-12 clarity pass). The
       metric label is not repeated (the select shows it); the
       space goes to a short plain gloss where the metric needs
       one and to the expanded source name, so no acronym stands
       bare at first appearance in any metric state. */
    var countedWhere = {
      workplace: "place of work",
      residence: "place of residence",
      area: "wider region"
    }[state.perspective];
    if (meta.basis && / vs |flow/.test(meta.basis)) {
      countedWhere = meta.basis.charAt(0).toLowerCase() +
        meta.basis.slice(1);
    }
    var basisDetail = "";
    if (state.perspective === "area") {
      basisDetail = state.metric === "area_median_wage"
        ? (state.areaSystem === "msa"
            ? "metro/nonmetro areas (Virginia part where labeled)"
            : "workforce regions (LWDA = Local Workforce " +
              "Development Areas)")
        : "workforce regions only (LWDA = Local Workforce " +
          "Development Areas; no metro projection)";
    } else if (state.metric === "jobs_per_100") {
      basisDetail = "resident workers = working or looking";
    } else if (state.metric === "federal_share") {
      basisDetail = "employer is the federal government; " +
        "contractors count as private";
    }
    /* Grey-county context rides on this line (it used to sit
       below the map, split from the orientation caption):
       dynamic per metric -- ghost values exist only on the
       weekly-pay and unemployment layers, with the
       unemployment vintage mismatch named; every other layer
       says no value here. Short copy is measured: desktop
       stays in the 2-line reserve, mobile in 5 lines. */
    var ghostContext = "";
    if (state.ghostPaths.length) {
      ghostContext = state.metric === "unemployment"
        ? "Grey = outside Virginia, context only (theirs " +
          "Oct 2026; Virginia Sep 2026)"
        : state.metric === "weekly_wage"
          ? "Grey = outside Virginia, context only (hover: " +
            "same 2025 count)"
          : "Grey = outside Virginia, context only (no value here)";
    }
    $("basis-line").innerHTML =
      '<strong class="basis-label">Counted where:</strong> ' +
      esc(countedWhere) +
      (basisDetail ? " \u00B7 " + esc(basisDetail) : "") +
      (meta.period ? " \u00B7 Source: " + esc(meta.period) : "") +
      (meta.unit ? " \u00B7 " + esc(meta.unit) : "") +
      (ghostContext ? " \u00B7 " + esc(ghostContext) : "");
    /* First "covered" in the definition line is a term-button;
       the rest of the line stays plain escaped text. */
    $("metric-definition").innerHTML = esc(meta.definition || "")
      .replace(/\bcovered\b/i, function (word) {
        return termButton("covered-jobs", word);
      });
    $("map-heading").textContent =
      PERSPECTIVES[state.perspective].heading;
    $("perspective-definition").textContent =
      PERSPECTIVES[state.perspective].description;
    document.querySelectorAll("[data-perspective]").forEach(function (b) {
      var active = b.dataset.perspective === state.perspective;
      b.setAttribute("aria-checked", active ? "true" : "false");
      /* Roving tabindex: the checked radio is the group's one
         tab stop; arrows move within the group. */
      b.tabIndex = active ? 0 : -1;
    });
    syncAreaToggles();
    /* The area-system toggle only changes the median-wage layer;
       projections/openings are LWDA-only, so hide the control
       there instead of leaving a decorative toggle. */
    $("area-system-control").hidden =
      !(state.perspective === "area" &&
        state.metric === "area_median_wage");
    var sel = $("metric-select");
    if (sel.value !== state.metric) { sel.value = state.metric; }
    /* Under the map, so it never pushes the map below the fold;
       re-rendered on every metric/perspective/locality/compare
       change because paintMap runs on each refresh. */
    renderHistogram();
  }

  /* ---- Charts (Bundle B): hand-rolled divs, no library.
     Every chart is a figure with role="img" and an aria-label
     carrying the takeaway numbers; the kv rows / data tables
     stay in place, so charts supplement, never replace, exact
     values. Colors come from the Slate/ramp CSS variables, so
     dark and light work unchanged. Updates
     are instant swaps (no transitions to reduce). The pure
     *Model functions are exported for the chart-honesty guard
     tests, which recompute from the shipped data. ---- */
  function quantile(sorted, p) {
    var i = (sorted.length - 1) * p, lo = Math.floor(i);
    var hi = Math.min(lo + 1, sorted.length - 1);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (i - lo);
  }
  /* Distribution bins for one metric. A long tail is never
     silently truncated: a very skewed positive metric (federal
     share, max/min in the hundreds) gets a log axis; otherwise
     an IQR-fence cap is applied per side only when it really
     shrinks the axis, and the values beyond it are grouped
     into the edge bar and annotated by the caller (under/over
     counts + true min/max ride along in the model). */
  function distributionModel(values, binCount) {
    var vals = values.map(num).filter(function (v) { return v !== null; })
      .sort(function (x, y) { return x - y; });
    if (!vals.length) { return null; }
    var min = vals[0], max = vals[vals.length - 1];
    var log = min > 0 && max / min >= 50;
    var lo = min, hi = max, under = 0, over = 0;
    if (!log && vals.length >= 8 && max > min) {
      var q1 = quantile(vals, 0.25), q3 = quantile(vals, 0.75);
      var iqr = q3 - q1, range = max - min;
      var lf = q1 - 1.5 * iqr, uf = q3 + 1.5 * iqr;
      var nUnder = vals.filter(function (v) { return v < lf; }).length;
      var nOver = vals.filter(function (v) { return v > uf; }).length;
      if (nUnder >= 2 && (lf - min) / range >= 0.1) {
        lo = lf; under = nUnder;
      }
      if (nOver >= 2 && (max - uf) / range >= 0.1) {
        hi = uf; over = nOver;
      }
    }
    if (hi <= lo) { hi = lo + 1; }
    function t(v) { return log ? Math.log10(Math.max(v, 1e-9)) : v; }
    var tlo = t(lo), thi = t(hi), bins = [], i;
    for (i = 0; i < binCount; i += 1) { bins.push(0); }
    vals.forEach(function (v) {
      if (v < lo || v > hi) { return; } /* edge bars, see caller */
      var idx = Math.floor((t(v) - tlo) / (thi - tlo) * binCount);
      bins[Math.max(0, Math.min(binCount - 1, idx))] += 1;
    });
    return { n: vals.length, missing: values.length - vals.length,
             min: min, max: max, lo: lo, hi: hi, under: under,
             over: over, log: log, bins: bins,
             median: quantile(vals, 0.5) };
  }
  function distributionPos(model, v) {
    function t(x) { return model.log ? Math.log10(Math.max(x, 1e-9)) : x; }
    var p = (t(v) - t(model.lo)) / (t(model.hi) - t(model.lo)) * 100;
    return Math.max(0, Math.min(100, p));
  }
  var AREA_FIELDS = { area_median_wage: "median_wage",
                      proj_growth: "proj_growth_pct",
                      openings_per_1000: "openings_per_1000" };
  /* The values a metric's histogram counts. Area metrics count
     AREAS once each (14 workforce regions / 15 metro areas),
     never the 133 localities repeating their region's value. */
  function metricDistribution(data, metric, areaSystem) {
    var raw = (data.metrics && data.metrics[metric]) || {};
    var perspective = normalizePerspective(raw.perspective, metric);
    if (perspective === "area") {
      var system = metric === "area_median_wage" ? areaSystem : "lwda";
      var areas = (data.areas && data.areas[system]) || [];
      return { values: areas.map(function (a) {
                 return a[AREA_FIELDS[metric]];
               }),
               label: areas.length + (system === "msa"
                 ? " metro/nonmetro areas" : " workforce regions"),
               unit: system === "msa" ? "areas" : "regions",
               system: system };
    }
    return { values: data.localities.map(function (loc) {
               return get(loc.metrics, metric);
             }),
             label: data.localities.length + " localities",
             unit: "localities", system: null };
  }
  /* Statewide value for the histogram line, only where the data
     build ships one; never derived in JS from other layers. */
  function stateValueFor(metric, data) {
    var d = data || state.data;
    var s = (d && d.meta && d.meta.state) || {};
    if (metric === "weekly_wage") { return num(s.weekly_wage); }
    if (metric === "area_median_wage") { return num(s.median_wage_oews); }
    return null;
  }
  function chartFigure(title, aria, body, caption, captionCls) {
    /* div, not figure: role="img" is not an allowed role on
       <figure> (axe aria-allowed-role). */
    return '<div class="chart" role="img" aria-label="' + esc(aria) +
      '"><p class="chart-title">' + esc(title) +
      "</p>" + body +
      (caption ? '<p class="chart-caption' +
        (captionCls ? " " + captionCls : "") + '">' +
        esc(caption) + "</p>" : "") +
      "</div>";
  }
  function renderHistogram() {
    var box = $("metric-chart");
    if (!box || !state.data) { return; }
    var meta = metricMeta(state.metric);
    var dist = metricDistribution(state.data, state.metric,
                                  state.areaSystem);
    var model = distributionModel(dist.values,
      dist.unit === "localities" ? 14 : 9);
    if (!model) { box.innerHTML = ""; return; }
    var markers = [];
    function addMarker(slug, prefix, cls) {
      var loc = slug && state.bySlug[slug];
      if (!loc) { return; }
      var v = currentValue(loc);
      if (v === null) { return; }
      markers.push({ label: prefix + loc.name, value: v, cls: cls,
                     pos: distributionPos(model, v) });
    }
    addMarker(state.selected, "Selected: ", "marker-selected");
    addMarker(state.compareA, "Compare A: ", "marker-compare-a");
    addMarker(state.compareB, "Compare B: ", "marker-compare-b");
    var stateVal = stateValueFor(state.metric);
    if (stateVal !== null) {
      markers.push({ label: "Virginia", value: stateVal,
                     cls: "marker-state",
                     pos: distributionPos(model, stateVal) });
    }
    /* Marker labels sit in a legend row above the plot (chips
       positioned on the lines overlapped on mobile); each line
       style matches its legend swatch. */
    var maxBin = Math.max.apply(null,
      model.bins.concat([model.under, model.over, 1]));
    function bar(count, overflow) {
      return '<div class="hist-col"><span class="hist-count">' +
        (count || "") + '</span><div class="hist-bar' +
        (overflow ? " hist-overflow" : "") + '" style="height:' +
        (count / maxBin * 100).toFixed(1) + '%"></div></div>';
    }
    var bars = (model.under ? bar(model.under, true) : "") +
      model.bins.map(function (count) { return bar(count, false); })
        .join("") +
      (model.over ? bar(model.over, true) : "");
    var legend = markers.length
      ? '<ul class="chart-labels hist-legend">' + markers.map(function (m) {
          return '<li><span class="hist-swatch ' + m.cls + '"></span>' +
            esc(m.label) + " <strong>" +
            esc(fmtValue(m.value, meta.format)) + "</strong></li>";
        }).join("") + "</ul>"
      : "";
    var lines = markers.map(function (m) {
      return '<span class="hist-line ' + m.cls + '" style="left:' +
        m.pos.toFixed(1) + '%"></span>';
    }).join("");
    var ticks = [{ v: model.lo, text: (model.under ? "\u2264" : "") +
                   fmtBreak(model.lo, meta.format) },
                 { v: model.hi, text: (model.over ? "\u2265" : "") +
                   fmtBreak(model.hi, meta.format) }];
    if (model.log) {
      [1, 10].forEach(function (v) {
        if (v > model.lo && v < model.hi) {
          ticks.push({ v: v, text: fmtBreak(v, meta.format) });
        }
      });
    } else {
      var mid = (model.lo + model.hi) / 2;
      ticks.push({ v: mid, text: fmtBreak(mid, meta.format) });
    }
    var axis = ticks.map(function (tick) {
      var pos = distributionPos(model, tick.v);
      var cls = pos < 8 ? " tick-left" : pos > 92 ? " tick-right" : "";
      return '<span class="hist-tick' + cls + '" style="left:' +
        pos.toFixed(1) + '%">' + esc(tick.text) + "</span>";
    }).join("");
    var notes = [];
    if (model.log) {
      notes.push("Log scale: equal steps multiply by 10.");
    }
    if (model.under) {
      notes.push(model.under + " " + dist.unit + " below " +
        fmtValue(model.lo, meta.format) + " (down to " +
        fmtValue(model.min, meta.format) +
        ") grouped in the left bar.");
    }
    if (model.over) {
      notes.push(model.over + " " + dist.unit + " above " +
        fmtValue(model.hi, meta.format) + " (up to " +
        fmtValue(model.max, meta.format) +
        ") grouped in the right bar.");
    }
    if (model.missing) {
      notes.push(model.missing + " " + dist.unit +
        " not published and not counted.");
    }
    /* Basis/period already sit in the basis line above the map;
       repeating them here only made the caption wrap taller. */
    var caption = "Each bar counts " + dist.unit +
      " in that range; " + dist.label + " in all" +
      (dist.unit === "localities" ? "" :
        ", each region counted once") +
      "." + (notes.length ? " " + notes.join(" ") : "");
    var aria = "Distribution of " + meta.label + " across " +
      dist.label + ": range " + fmtValue(model.min, meta.format) +
      " to " + fmtValue(model.max, meta.format) +
      ", middle value " + fmtValue(model.median, meta.format) + ". " +
      markers.map(function (m) {
        return m.label + " " + fmtValue(m.value, meta.format);
      }).join("; ") + (markers.length ? ". " : "") + caption;
    box.innerHTML = chartFigure(
      "How " + dist.label + " compare: " + meta.label, aria,
      legend + '<div class="hist-plot">' + lines +
        '<div class="hist-bars">' + bars + "</div>" +
        '<div class="hist-axis">' + axis + "</div></div>",
      caption);
  }

  /* 100% stack: segment widths normalized to the shipped total
     (rounding), labels show the shipped shares themselves. */
  function stackModel(parts) {
    var clean = parts.filter(function (p) { return num(p.value) !== null; });
    var total = clean.reduce(function (s, p) { return s + num(p.value); }, 0);
    return clean.map(function (p) {
      return { label: p.label, cls: p.cls, value: num(p.value),
               width: total > 0 ? num(p.value) / total * 100 : 0 };
    });
  }
  function stackChart(title, parts, caption) {
    var segs = stackModel(parts);
    if (!segs.length) { return ""; }
    var aria = title + ": " + segs.map(function (s) {
      return s.label + " " + fmtValue(s.value, "pct");
    }).join(", ") + ". " + caption;
    var bar = '<div class="stack-bar chart-stack">' + segs.map(function (s) {
      return '<span class="seg ' + s.cls + '" style="width:' +
        s.width.toFixed(1) + '%">' +
        (s.width >= 13 ? esc(fmtValue(s.value, "pct")) : "") + "</span>";
    }).join("") + "</div>";
    var labels = '<ul class="chart-labels">' + segs.map(function (s) {
      return '<li><span class="chart-swatch ' + s.cls + '"></span>' +
        esc(s.label) + " <strong>" + esc(fmtValue(s.value, "pct")) +
        "</strong></li>";
    }).join("") + "</ul>";
    return chartFigure(title, aria, bar + labels, caption);
  }
  function commuteSegments(c) {
    if (num(c.in_locality_share) === null ||
        num(c.in_state_share) === null) { return []; }
    return [
      { label: "Home locality", cls: "seg-a",
        value: num(c.in_locality_share) },
      { label: "Elsewhere in Virginia", cls: "seg-b",
        value: Math.round((c.in_state_share - c.in_locality_share) * 10) / 10 },
      { label: "Out of state", cls: "seg-c",
        value: Math.round((100 - c.in_state_share) * 10) / 10 }
    ];
  }
  function ownershipSegments(shares) {
    return [
      { label: "Federal", cls: "seg-c", value: shares.federal },
      { label: "State government", cls: "seg-b", value: shares.state },
      { label: "Local government", cls: "seg-d", value: shares.local },
      { label: "Private", cls: "seg-a", value: shares.private }
    ];
  }
  /* Horizontal share bars; width is share of the largest row,
     the printed value is the share itself. */
  function hbarChart(title, rows, caption) {
    var clean = rows.filter(function (r) { return num(r.value) !== null; });
    if (!clean.length) { return ""; }
    var max = Math.max.apply(null, clean.map(function (r) {
      return num(r.value);
    }).concat([0.1]));
    var aria = title + ": " + clean.map(function (r) {
      return r.label + " " + fmtValue(r.value, "pct");
    }).join(", ") + ". " + caption;
    var body = clean.map(function (r) {
      return '<div class="hbar-row"><span class="hbar-label">' +
        esc(r.label) + '</span><span class="hbar-track">' +
        '<span class="hbar' + (r.cls ? " " + r.cls : "") +
        '" style="width:' + (num(r.value) / max * 100).toFixed(1) +
        '%"></span></span><span class="hbar-val">' +
        esc(fmtValue(r.value, "pct")) + "</span></div>";
    }).join("");
    return chartFigure(title, aria, body, caption);
  }
  function destinationRows(c) {
    var dests = (c.destinations || []).slice(0, 5);
    var rows = dests.map(function (d) {
      return { label: d.name + (d.state && d.state !== "VA"
                 ? ", " + d.state : ""),
               value: num(d.share) };
    });
    var shown = rows.reduce(function (s, r) {
      return s + (r.value || 0);
    }, 0);
    if (rows.length) {
      rows.push({ label: "All other places", cls: "hbar-other",
                  value: Math.round((100 - shown) * 10) / 10 });
    }
    return rows;
  }
  function industryRows(mix) {
    var sorted = (mix || []).slice().sort(function (x, y) {
      return (num(y.share) || 0) - (num(x.share) || 0);
    });
    var rows = sorted.slice(0, 8).map(function (m) {
      return { label: m.name, value: num(m.share) };
    });
    var rest = sorted.slice(8).reduce(function (s, m) {
      return s + (num(m.share) || 0);
    }, 0);
    if (sorted.length > 8) {
      rows.push({ label: "All other industries", cls: "hbar-other",
                  value: Math.round(rest * 10) / 10 });
    }
    return rows;
  }

  /* Pay-vs-budget dumbbell: two separate markers on a 0-2x
     scale, never blended. A ratio past 2x is pinned at the edge
     and labeled off scale, never silently clipped. */
  function dumbbellModel(p, annualPay, regionMedian, regionName) {
    function marker(key, label, ratio, pay) {
      var r = num(ratio);
      return { key: key, label: label, ratio: r, pay: num(pay),
               pos: r === null ? null
                 : Math.max(0, Math.min(100, r / 2 * 100)),
               offScale: r !== null && r > 2 };
    }
    return { budget: num(p.epi_budget), markers: [
      marker("mean", "Average (mean) pay per job located here",
             p.ratio_qcew_mean, annualPay),
      marker("median", "Typical (median) pay, " + regionName,
             p.ratio_oews_median, regionMedian)
    ] };
  }
  function dumbbellChart(loc, p, annualPay, regionMedian, regionName) {
    var model = dumbbellModel(p, annualPay, regionMedian, regionName);
    if (model.budget === null ||
        model.markers.some(function (m) { return m.ratio === null; })) {
      return "";
    }
    var caption = "Each marker is that pay divided by the " +
      "Economic Policy Institute (EPI) " +
      "one-adult budget for " + loc.name + " (" +
      fmtValue(model.budget, "currency") +
      " = 1.00\u00D7). The two markers measure different " +
      "geographies and are never blended or averaged.";
    var aria = "Pay compared with a basic one-adult budget in " +
      loc.name + ": " + model.markers.map(function (m) {
        return m.label + " " + fmtValue(m.pay, "currency") +
          ", " + fmtValue(m.ratio, "ratio") + " the budget";
      }).join("; ") + ". " + caption;
    var legend = '<ul class="chart-labels dumbbell-labels">' +
      '<li><span class="dumbbell-budget-swatch"></span>Budget: ' +
      "<strong>" + esc(fmtValue(model.budget, "currency")) +
      " = 1.00\u00D7</strong></li>" +
      model.markers.map(function (m) {
        return '<li><span class="dumbbell-dot dot-' + m.key +
          '"></span>' + esc(m.label) + ": <strong>" +
          esc(fmtValue(m.pay, "currency")) + " \u00B7 " +
          esc(fmtValue(m.ratio, "ratio")) + "</strong>" +
          (m.offScale ? " (past the 2.00\u00D7 edge of this scale)" : "") +
          "</li>";
      }).join("") + "</ul>";
    var track = '<div class="dumbbell-track">' +
      '<span class="dumbbell-budget" style="left:50%"></span>' +
      model.markers.map(function (m) {
        return '<span class="dumbbell-marker dot-' + m.key +
          '" data-ratio="' + m.ratio + '" style="left:' +
          m.pos.toFixed(1) + '%"></span>';
      }).join("") + "</div>" +
      '<div class="dumbbell-axis">' +
      ["0", "0.50\u00D7", "1.00\u00D7 budget", "1.50\u00D7",
       "2.00\u00D7"]
        .map(function (tick, i) {
          return '<span style="left:' + (i * 25) + '%">' +
            esc(tick) + "</span>";
        }).join("") + "</div>";
    return chartFigure("Two pay markers against the budget",
                       aria, legend + track, caption);
  }

  /* Explorer wage ranges: regions sorted by median, the band is
     the middle half (25th-75th percentile), the dot the median.
     Not-published regions are text rows with no band at all. */
  function rangeModel(areas, occ, system) {
    var rows = areas.map(function (area) {
      var cell = occCellFor(occ, system, area.id);
      var published = !cell.status && num(cell.median) !== null;
      return { name: area.name, vaPart: !!area.va_part,
               published: published,
               p25: published ? num(cell.p25) : null,
               median: published ? num(cell.median) : null,
               p75: published ? num(cell.p75) : null };
    });
    rows.sort(function (x, y) {
      if (x.published && y.published) { return y.median - x.median; }
      if (x.published) { return -1; }
      if (y.published) { return 1; }
      return x.name.localeCompare(y.name);
    });
    return rows;
  }
  function shortRegionName(name) {
    return String(name || "")
      .replace(/\s*\(LWDA [IVX]+\)$/, "")
      .replace(/ Metropolitan Statistical Area( VA Part)?$/,
               function (m, part) { return part ? " (Virginia part)" : ""; })
      .replace(/, VA$/, "");
  }
  function rangeChart(occ, areas, systemLabel, period) {
    var rows = rangeModel(areas, occ, state.explorerSystem);
    var st = occ.state || {};
    var published = rows.filter(function (r) { return r.published; });
    if (!published.length) { return ""; }
    var lows = published.map(function (r) { return r.p25; })
      .concat(num(st.p25) !== null ? [num(st.p25)] : []);
    var highs = published.map(function (r) { return r.p75; })
      .concat(num(st.p75) !== null ? [num(st.p75)] : []);
    var lo = Math.min.apply(null, lows), hi = Math.max.apply(null, highs);
    var pad = (hi - lo) * 0.04 || 1000;
    lo -= pad; hi += pad;
    function pos(v) {
      return Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100));
    }
    function band(p25, median, p75, cls) {
      var html = "";
      if (num(st.p25) !== null && num(st.p75) !== null && cls) {
        html += '<span class="range-state-band" style="left:' +
          pos(st.p25).toFixed(1) + "%;width:" +
          (pos(st.p75) - pos(st.p25)).toFixed(1) + '%"></span>';
      }
      if (p25 !== null && p75 !== null) {
        html += '<span class="range-band' + (cls ? " " + cls : "") +
          '" style="left:' + pos(p25).toFixed(1) + "%;width:" +
          Math.max(0.8, pos(p75) - pos(p25)).toFixed(1) + '%"></span>';
      }
      if (num(st.median) !== null && cls) {
        html += '<span class="range-state-line" style="left:' +
          pos(st.median).toFixed(1) + '%"></span>';
      }
      return html + '<span class="range-dot" style="left:' +
        pos(median).toFixed(1) + '%"></span>';
    }
    var missing = rows.length - published.length;
    var caption = "Band = the middle half of workers (25th to " +
      "75th percentile); dot = typical (median) pay. Dashed " +
      "outline = Virginia's middle half, dashed line = Virginia " +
      "median (" + fmtValue(st.median, "currency") + "). " +
      systemLabel + (period ? ", " + period : "") +
      ". Not published means withheld for privacy or too few " +
      "jobs to report \u2014 never zero.";
    var aria = occ.title + " pay by region, sorted by typical " +
      "(median) pay: highest " + published[0].name + " " +
      fmtValue(published[0].median, "currency") + ", lowest " +
      published[published.length - 1].name + " " +
      fmtValue(published[published.length - 1].median, "currency") +
      "; Virginia median " + fmtValue(st.median, "currency") +
      ", middle half " + fmtValue(st.p25, "currency") + " to " +
      fmtValue(st.p75, "currency") + ". " + missing +
      " regions not published. " + caption;
    var body = '<div class="range-row range-state-row">' +
      '<span class="range-name">Virginia (statewide)</span>' +
      '<span class="range-track">' +
      band(num(st.p25), num(st.median), num(st.p75), "") +
      '</span><span class="range-val">' +
      esc(fmtValue(st.median, "currency")) + "</span></div>" +
      rows.map(function (r) {
        if (!r.published) {
          return '<div class="range-row range-missing">' +
            '<span class="range-name">' +
            esc(shortRegionName(r.name)) +
            (r.vaPart && r.name.indexOf("VA Part") === -1
              ? " (Virginia part)" : "") +
            '</span><span class="range-notpub">not published</span>' +
            '<span class="range-val"></span></div>';
        }
        return '<div class="range-row"><span class="range-name">' +
          esc(shortRegionName(r.name)) +
          '</span><span class="range-track">' +
          band(r.p25, r.median, r.p75, "range-region") +
          '</span><span class="range-val">' +
          esc(fmtValue(r.median, "currency")) + "</span></div>";
      }).join("") +
      '<div class="range-row range-axis"><span></span>' +
      '<span class="range-ticks">' +
      [lo + pad, (lo + hi) / 2, hi - pad].map(function (v, i) {
        return '<span style="left:' + (i * 50) + '%">' +
          esc(fmtBreak(v, "currency")) + "</span>";
      }).join("") + "</span><span></span></div>";
    return chartFigure(
      "Typical pay and the middle half, by region", aria, body, caption);
  }

  /* ---- Charts (Bundle C): sector bars, openings split, BEA
     composition, compare dumbbell, labeled mini line charts,
     wage-tier and growth bars. Same craft rules as Bundle B:
     role="img" aria takeaway, direct labels, basis + data
     period in the caption, kv tables retained. The pure
     *Model functions are exported for the chart-honesty guard
     tests, which recompute from the shipped data. ---- */

  /* Largest published private industries by job COUNT only
     (never shares: withheld cells make shares unknowable).
     Withheld industries carry no employment, no wage and no
     bar width, and are never sorted into the ranking. */
  function sectorModel(w) {
    var published = (w.sectors || [])
      .filter(function (s) { return !s.suppressed &&
        num(s.employment) !== null; })
      .slice()
      .sort(function (x, y) { return y.employment - x.employment; })
      .slice(0, 8);
    var max = published.length ? published[0].employment : 0;
    var withheld = (w.suppressed_sectors || []).slice();
    return {
      rows: published.map(function (s) {
        return { name: s.name, employment: num(s.employment),
                 weeklyWage: num(s.weekly_wage), suppressed: false,
                 width: max > 0 ? s.employment / max * 100 : 0 };
      }),
      withheld: withheld.map(function (name) {
        return { name: name, employment: null, weeklyWage: null,
                 suppressed: true, width: null };
      }),
      withheldCount: num(w.suppressed_sector_count) !== null
        ? num(w.suppressed_sector_count) : withheld.length,
      sectorCount: num(w.sector_count) || 20
    };
  }
  function sectorChart(loc, w) {
    var model = sectorModel(w);
    if (!model.rows.length && !model.withheld.length) { return ""; }
    var caption = model.withheldCount + " of " + model.sectorCount +
      " industries withheld for privacy \u2014 a withheld " +
      "industry could be larger than some shown, so this is " +
      "not a ranking of all industries. Bars are job counts " +
      "only, never shares. Place of work, private industries, " +
      "federal job count (QCEW)" + periodOf("qcew") +
      "; exact counts and pay are in the table above.";
    var top = model.rows[0];
    var aria = "Largest published private industries in " +
      loc.name + " by jobs located here" +
      (top ? ": " + model.rows.map(function (r) {
        return r.name + " " + fmtInt(r.employment) + " jobs, " +
          fmtValue(r.weeklyWage, "currency_week") + " average pay";
      }).join("; ") : "") + ". " + caption +
      (model.withheld.length
        ? " Withheld: " + model.withheld.map(function (r) {
            return r.name;
          }).join(", ") + "."
        : "");
    var body = model.rows.map(function (r) {
      return '<div class="hbar-row sector-row">' +
        '<span class="hbar-label">' + esc(r.name) + "</span>" +
        '<span class="hbar-track"><span class="hbar" style="width:' +
        r.width.toFixed(1) + '%"></span></span>' +
        '<span class="hbar-val">' + esc(fmtInt(r.employment)) +
        " jobs \u00B7 " +
        esc(fmtValue(r.weeklyWage, "currency_week")) +
        "</span></div>";
    }).join("") + model.withheld.map(function (r) {
      /* No bar element and no width: the hatched tag says the
         figure exists but is withheld, without implying a size
         or a place in the ranking. */
      return '<div class="hbar-row sector-row sector-withheld-row">' +
        '<span class="hbar-label">' + esc(r.name) + "</span>" +
        '<span class="sector-withheld">withheld for privacy</span>' +
        '<span class="hbar-val"></span></div>';
    }).join("");
    return chartFigure(
      "Largest published private industries (jobs \u00B7 average " +
      "weekly pay)", aria, body, caption, "chart-caption-strong");
  }

  /* Openings split, decade integers as published. Per-year and
     per-1,000-jobs figures are derived here for display; the
     shipped decade values reconcile exactly to the canonical
     CSV (replacements + growth = total, negative growth kept). */
  function openingsModel(o) {
    if (!o || num(o.replacements) === null ||
        num(o.growth_openings) === null ||
        num(o.total_openings) === null || !num(o.base_emp)) {
      return null;
    }
    function per1000(decade) {
      return decade / 10 / o.base_emp * 1000;
    }
    return {
      baseEmp: num(o.base_emp),
      replacements: num(o.replacements),
      growth: num(o.growth_openings),
      total: num(o.total_openings),
      annual: { replacements: o.replacements / 10,
                growth: o.growth_openings / 10,
                total: o.total_openings / 10 },
      per1000: { replacements: per1000(o.replacements),
                 growth: per1000(o.growth_openings),
                 total: per1000(o.total_openings) }
    };
  }
  function openingsChart(loc, regionName, regionOpenings,
                         stateOpenings) {
    var region = openingsModel(regionOpenings);
    var stateM = openingsModel(stateOpenings);
    if (!region) { return ""; }
    var rows = [{ name: regionName, model: region }];
    if (stateM) { rows.push({ name: "Virginia (statewide)",
                              model: stateM }); }
    var lo = Math.min.apply(null, [0].concat(rows.map(function (r) {
      return r.model.per1000.growth;
    })));
    var hi = Math.max.apply(null, rows.map(function (r) {
      return r.model.per1000.replacements +
        Math.max(0, r.model.per1000.growth);
    }));
    function pos(v) { return (v - lo) / (hi - lo) * 100; }
    function signed(v) {
      return (v > 0 ? "+" : v < 0 ? "\u2212" : "") +
        fmtInt(Math.abs(v));
    }
    function rowHtml(r) {
      var m = r.model, p = m.per1000;
      var growthSeg = p.growth >= 0
        ? '<span class="openings-seg openings-growth-pos" style="left:' +
          pos(p.replacements).toFixed(1) + "%;width:" +
          (pos(p.replacements + p.growth) -
           pos(p.replacements)).toFixed(1) + '%"></span>'
        : '<span class="openings-seg openings-negative" style="left:' +
          pos(p.growth).toFixed(1) + "%;width:" +
          (pos(0) - pos(p.growth)).toFixed(1) + '%"></span>';
      return '<div class="openings-row"><span class="range-name">' +
        esc(r.name) + '</span><span class="openings-track">' +
        '<span class="openings-seg seg-a" style="left:' +
        pos(0).toFixed(1) + "%;width:" +
        (pos(p.replacements) - pos(0)).toFixed(1) + '%"></span>' +
        growthSeg +
        '<span class="openings-total" style="left:' +
        pos(p.total).toFixed(1) + '%"></span>' +
        '<span class="openings-zero" style="left:' +
        pos(0).toFixed(1) + '%"></span></span>' +
        '<span class="range-val">' + esc(fmtInt(m.annual.total)) +
        "/yr</span></div>" +
        '<ul class="chart-labels openings-labels">' +
        '<li><span class="chart-swatch seg-a"></span>Replacements ' +
        "<strong>" + esc(fmtInt(m.annual.replacements)) +
        "/year</strong> (" + p.replacements.toFixed(1) +
        " per 1,000 jobs)</li>" +
        '<li><span class="chart-swatch ' +
        (p.growth >= 0 ? "openings-growth-pos" : "openings-negative-swatch") +
        '"></span>Growth <strong>' + esc(signed(m.annual.growth)) +
        "/year</strong> (" +
        (p.growth > 0 ? "+" : "") + p.growth.toFixed(1) +
        " per 1,000 jobs)</li>" +
        "<li>Total openings <strong>" +
        esc(fmtInt(m.annual.total)) + "/year</strong> (" +
        p.total.toFixed(1) + " per 1,000 jobs)</li></ul>";
    }
    var caption = "Projected, 2022\u20132032 average year. Most " +
      "openings are replacements \u2014 people leaving an " +
      "occupation (retiring, switching fields); only some are " +
      "brand-new jobs from growth, and growth can be negative " +
      "while replacements stay large. Bars are scaled per " +
      "1,000 jobs so regions of different sizes compare; " +
      "labels give openings per year. The vertical tick marks " +
      "total openings. Region figure for " + regionName +
      ", not a " + loc.name + " figure; the statewide " +
      "projection is as published (regions are modeled " +
      "separately and do not sum exactly to it). Virginia " +
      "Works long-term projections.";
    var aria = "Where yearly job openings come from, projected " +
      "2022\u20132032 average year: " + rows.map(function (r) {
        return r.name + " " + fmtInt(r.model.annual.total) +
          " openings a year, of which replacements " +
          fmtInt(r.model.annual.replacements) + " and growth " +
          signed(r.model.annual.growth);
      }).join("; ") + ". " + caption;
    return chartFigure(
      "Where yearly openings come from: replacements vs growth",
      aria, rows.map(rowHtml).join(""), caption);
  }

  /* BEA composition: net earnings + government programs +
     dividends/interest/rent (computed remainder) = 100%.
     Proprietors' income is already inside net earnings, so it
     is a separate row, never a stack segment. */
  function beaModel(bea) {
    var net = num(bea.net_earnings_share);
    var transfer = num(bea.transfer_share);
    if (net === null || transfer === null) { return null; }
    var residual = Math.round((100 - net - transfer) * 10) / 10;
    return {
      segments: [
        { label: "Net earnings", cls: "seg-a", value: net },
        { label: "From government programs (transfer receipts)",
          cls: "seg-c", value: transfer },
        { label: "Dividends, interest and rent " +
                 "(computed remainder)",
          cls: "seg-b", value: residual }
      ],
      proprietors: num(bea.proprietors_share)
    };
  }
  function beaChart(bea) {
    var model = beaModel(bea);
    if (!model) { return ""; }
    var name = bea.name || "combined area";
    var segs = stackModel(model.segments);
    var caption = "Shares of personal income in " + name +
      " (Bureau of Economic Analysis, BEA, combined area" +
      periodOf("bea") + "), named as " +
      "published and never split into a locality-only figure. " +
      "Dividends, interest and rent is the computed remainder " +
      "(100% minus the other two). Self-employment and " +
      "small-business income (proprietors) is already counted " +
      "inside net earnings, so it is shown separately below " +
      "and never added again.";
    var aria = "Where residents\u2019 income comes from in " +
      name + ": " + segs.map(function (s) {
        return s.label + " " + fmtValue(s.value, "pct");
      }).join(", ") + "; of which self-employment and " +
      "small-business income (proprietors) " +
      fmtValue(model.proprietors, "pct") +
      ", already inside net earnings. " + caption;
    var bar = '<div class="stack-bar chart-stack">' +
      segs.map(function (s) {
        return '<span class="seg ' + s.cls + '" style="width:' +
          s.width.toFixed(1) + '%">' +
          (s.width >= 13 ? esc(fmtValue(s.value, "pct")) : "") +
          "</span>";
      }).join("") + "</div>";
    var labels = '<ul class="chart-labels">' + segs.map(function (s) {
      return '<li><span class="chart-swatch ' + s.cls +
        '"></span>' + esc(s.label) + " <strong>" +
        esc(fmtValue(s.value, "pct")) + "</strong></li>";
    }).join("") + "</ul>";
    var prop = "";
    if (model.proprietors !== null) {
      /* Separate marker row on a -5..15% scale (proprietors'
         share can be negative); not part of the stack. */
      var lo = -5, hi = 15;
      function pos(v) {
        return Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100));
      }
      var a = Math.min(pos(0), pos(model.proprietors));
      var b = Math.max(pos(0), pos(model.proprietors));
      prop = '<div class="bea-prop-row">' +
        '<span class="bea-prop-label">Of which: self-employment ' +
        "&amp; small-business income (proprietors), already " +
        "inside net earnings</span>" +
        '<span class="bea-prop-track">' +
        '<span class="bea-prop-zero" style="left:' +
        pos(0).toFixed(1) + '%"></span>' +
        '<span class="bea-prop-fill" style="left:' + a.toFixed(1) +
        "%;width:" + Math.max(0.8, b - a).toFixed(1) +
        '%"></span></span>' +
        '<span class="range-val">' +
        esc(fmtValue(model.proprietors, "pct")) + "</span></div>";
    }
    return chartFigure("Income composition \u2014 " + name,
                       aria, bar + labels + prop, caption);
  }

  /* Compare dumbbell for the currently selected map metric
     only (units differ across compare rows). Values are the
     shipped metric values themselves; area metrics warn when
     both localities share an area. */
  function compareModel(data, metric, areaSystem, slugA, slugB) {
    var bySlug = {};
    (data.localities || []).forEach(function (loc) {
      bySlug[loc.slug] = loc;
    });
    var a = bySlug[slugA], b = bySlug[slugB];
    if (!a || !b) { return null; }
    var raw = (data.metrics && data.metrics[metric]) || {};
    var perspective = normalizePerspective(raw.perspective, metric);
    var system = perspective !== "area" ? null
      : metric === "area_median_wage" ? areaSystem : "lwda";
    function areaFor(loc) {
      if (!system) { return null; }
      var ref = system === "msa" ? loc.msa : loc.lwda;
      var list = (data.areas && data.areas[system]) || [];
      for (var i = 0; i < list.length; i += 1) {
        if (ref && String(list[i].id) === String(ref.id)) {
          return list[i];
        }
      }
      return ref ? { id: ref.id, name: ref.name } : null;
    }
    function valueFor(loc) {
      if (metric === "area_median_wage") {
        var area = areaFor(loc);
        if (area && num(area.median_wage) !== null) {
          return num(area.median_wage);
        }
      }
      return num(get(loc.metrics, metric));
    }
    var dist = metricDistribution(data, metric, areaSystem);
    var vals = dist.values.map(num)
      .filter(function (v) { return v !== null; });
    var va = valueFor(a), vb = valueFor(b);
    var stateVal = stateValueFor(metric, data);
    var all = vals.concat([va, vb, stateVal]
      .filter(function (v) { return v !== null; }));
    if (!all.length) { return null; }
    var min = Math.min.apply(null, all), max = Math.max.apply(null, all);
    var pad = (max - min) * 0.06 || Math.abs(max) * 0.06 || 1;
    var lo = min - pad, hi = max + pad;
    function pos(v) {
      return v === null ? null
        : Math.max(0, Math.min(100, (v - lo) / (hi - lo) * 100));
    }
    var areaA = areaFor(a), areaB = areaFor(b);
    return {
      metric: metric, system: system, lo: lo, hi: hi,
      min: min, max: max,
      a: { slug: a.slug, name: a.name, value: va, pos: pos(va),
           areaName: areaA ? areaA.name : null },
      b: { slug: b.slug, name: b.name, value: vb, pos: pos(vb),
           areaName: areaB ? areaB.name : null },
      state: stateVal === null ? null
        : { name: "Virginia", value: stateVal, pos: pos(stateVal) },
      sameArea: !!(system && areaA && areaB &&
                   String(areaA.id) === String(areaB.id)),
      areaName: areaA ? areaA.name : null
    };
  }
  function renderCompareChart(a, b) {
    var box = $("compare-chart");
    if (!box) { return; }
    if (!a || !b || !state.data) { box.innerHTML = ""; return; }
    var meta = metricMeta(state.metric);
    var model = compareModel(state.data, state.metric,
                             state.areaSystem, a.slug, b.slug);
    if (!model) { box.innerHTML = ""; return; }
    var caption = meta.basis +
      (meta.period ? ", " + meta.period : "") +
      ". One measure at a time \u2014 the measure currently " +
      "shown on the map; every measure is in the table below." +
      (model.sameArea
        ? " Both localities are in the same area (" +
          model.areaName + "), so identical values are correct, " +
          "not a bug: this measure is published for the area, " +
          "not for each locality."
        : "");
    var aria = "Compare " + meta.label + ": " + a.name + " " +
      fmtValue(model.a.value, meta.format) + ", " + b.name + " " +
      fmtValue(model.b.value, meta.format) +
      (model.state ? ", Virginia " +
        fmtValue(model.state.value, meta.format) : "") +
      ". " + caption;
    function dot(m, cls) {
      return m.pos === null ? ""
        : '<span class="compare-dot ' + cls + '" data-slug="' +
          esc(m.slug || "virginia") + '" data-value="' + m.value +
          '" style="left:' + m.pos.toFixed(1) + '%"></span>';
    }
    var line = model.a.pos !== null && model.b.pos !== null
      ? '<span class="compare-line" style="left:' +
        Math.min(model.a.pos, model.b.pos).toFixed(1) +
        "%;width:" +
        Math.abs(model.b.pos - model.a.pos).toFixed(1) +
        '%"></span>' : "";
    var stateTick = model.state
      ? '<span class="compare-state" style="left:' +
        model.state.pos.toFixed(1) + '%"></span>' : "";
    var legend = '<ul class="chart-labels dumbbell-labels">' +
      [model.a, model.b].map(function (m, i) {
        return '<li><span class="dumbbell-dot dot-compare-' +
          (i === 0 ? "a" : "b") + '"></span>' + esc(m.name) +
          (m.areaName ? " (" + esc(m.areaName) + ")" : "") +
          ": <strong>" + esc(fmtValue(m.value, meta.format)) +
          "</strong></li>";
      }).join("") +
      (model.state
        ? '<li><span class="dumbbell-budget-swatch"></span>' +
          "Virginia: <strong>" +
          esc(fmtValue(model.state.value, meta.format)) +
          "</strong></li>" : "") + "</ul>";
    var track = '<div class="compare-track">' + line + stateTick +
      dot(model.a, "dot-compare-a") + dot(model.b, "dot-compare-b") +
      "</div>" +
      '<div class="dumbbell-axis">' +
      '<span style="left:' +
      ((model.min - model.lo) / (model.hi - model.lo) * 100)
        .toFixed(1) + '%;transform:translateX(-50%)">' +
      esc(fmtBreak(model.min, meta.format)) + "</span>" +
      '<span style="left:' +
      ((model.max - model.lo) / (model.hi - model.lo) * 100)
        .toFixed(1) + '%;transform:translateX(-50%)">' +
      esc(fmtBreak(model.max, meta.format)) + "</span></div>";
    box.innerHTML = chartFigure("Compare: " + meta.label, aria,
                                legend + track, caption,
                                model.sameArea
                                  ? "chart-caption-strong" : "");
  }

  /* Wage-tier gap: resident vs workplace top-tier shares on a
     common 0-100% scale, threshold in the title, gap in
     percentage points spelled out. */
  function wageTierModel(c) {
    var resident = num(c.resident_top_tier_share);
    var workplace = num(c.workplace_top_tier_share);
    if (resident === null || workplace === null) { return null; }
    return { resident: resident, workplace: workplace,
             gap: num(c.wage_tier_gap_pp) !== null
               ? num(c.wage_tier_gap_pp)
               : Math.round((resident - workplace) * 10) / 10 };
  }
  function wageTierChart(loc, c) {
    var model = wageTierModel(c);
    if (!model) { return ""; }
    var gapText = (model.gap > 0 ? "+" : "") +
      model.gap.toFixed(1) + " percentage points";
    var caption = "Gap (residents minus jobs here): " + gapText +
      ". The top pay tier is jobs paying more than $3,333 a " +
      "month; that cutoff is fixed in dollars, so compare " +
      "tiers within a year, not across years. Census job " +
      "flows (LODES)" + periodOf("lodes") +
      ": jobs, not people; self-employment excluded.";
    var aria = "Share of jobs paying over $3,333 a month in " +
      loc.name + ": residents " + fmtValue(model.resident, "pct") +
      ", jobs located here " + fmtValue(model.workplace, "pct") +
      ", gap " + gapText + ". " + caption;
    function row(label, value, cls) {
      return '<div class="hbar-row"><span class="hbar-label">' +
        esc(label) + '</span><span class="hbar-track">' +
        '<span class="hbar ' + cls + '" style="width:' +
        Math.max(0, Math.min(100, value)).toFixed(1) +
        '%"></span></span><span class="hbar-val">' +
        esc(fmtValue(value, "pct")) + "</span></div>";
    }
    return chartFigure(
      "High-pay jobs (over $3,333/month): residents vs jobs here",
      aria,
      row("Residents\u2019 jobs", model.resident, "hbar-tier-res") +
      row("Jobs located here", model.workplace, "hbar-tier-work") +
      '<p class="chart-gap">Gap: <strong>' + esc(gapText) +
      "</strong></p>",
      caption);
  }

  /* Job growth 1/5/10 years as diverging bars around zero. */
  function growthModel(w) {
    var rows = [["1 year", num(w.growth1)],
                ["5 years", num(w.growth5)],
                ["10 years", num(w.growth10)]]
      .filter(function (r) { return r[1] !== null; })
      .map(function (r) { return { label: r[0], value: r[1] }; });
    if (!rows.length) { return null; }
    var scale = Math.max.apply(null, rows.map(function (r) {
      return Math.abs(r.value);
    }).concat([10]));
    rows.forEach(function (r) {
      r.width = Math.abs(r.value) / scale * 50;
      r.left = r.value >= 0 ? 50 : 50 - r.width;
    });
    return { rows: rows, scale: scale };
  }
  function growthChart(loc, w) {
    var model = growthModel(w);
    if (!model) { return ""; }
    var caption = "Change in covered jobs located in " + loc.name +
      " (federal job count, QCEW, yearly averages). The " +
      "5-year bar starts at the 2020 pandemic trough, so it " +
      "flatters places that fell furthest in 2020; the 1- and " +
      "10-year bars are shown alongside for that reason.";
    var aria = "Job growth in " + loc.name + ": " +
      model.rows.map(function (r) {
        return r.label + " " + fmtValue(r.value, "pct_signed");
      }).join(", ") + ". " + caption;
    var body = model.rows.map(function (r) {
      return '<div class="hbar-row"><span class="hbar-label">' +
        esc(r.label) + '</span><span class="diverging-track">' +
        '<span class="diverging-zero"></span>' +
        '<span class="diverging-bar ' +
        (r.value >= 0 ? "diverging-pos" : "diverging-neg") +
        '" style="left:' + r.left.toFixed(1) + "%;width:" +
        Math.max(0.6, r.width).toFixed(1) +
        '%"></span></span><span class="hbar-val">' +
        esc(fmtValue(r.value, "pct_signed")) + "</span></div>";
    }).join("");
    return chartFigure("Job growth here: 1, 5 and 10 years",
                       aria, body, caption);
  }

  /* Labeled mini line chart (sparkline upgrade): first/last
     and range labels, optional reference line, shaded missing
     gap, hollow preliminary last point, and a marked point.
     The y-axis is zoomed to the data range and says so via
     the printed min/max; nulls break the line, never fill. */
  function miniLineChart(opts) {
    var points = opts.points || [];
    var vals = points.map(function (p) { return num(p[1]); })
      .filter(function (v) { return v !== null; });
    if (vals.length < 2) { return ""; }
    var ref = opts.refValue !== undefined ? num(opts.refValue) : null;
    var lo = Math.min.apply(null, vals.concat(ref !== null ? [ref] : []));
    var hi = Math.max.apply(null, vals.concat(ref !== null ? [ref] : []));
    if (hi <= lo) { hi = lo + 1; }
    var padY = (hi - lo) * 0.12;
    lo -= padY; hi += padY;
    var W = 320, H = 118, L = 40, R = 8, T = 14, B = 20;
    function x(i) {
      return L + i / (points.length - 1) * (W - L - R);
    }
    function y(v) { return T + (hi - v) / (hi - lo) * (H - T - B); }
    var segs = [], cur = [];
    points.forEach(function (p, i) {
      var v = num(p[1]);
      if (v === null) {
        if (cur.length) { segs.push(cur); cur = []; }
      } else { cur.push(x(i).toFixed(1) + "," + y(v).toFixed(1)); }
    });
    if (cur.length) { segs.push(cur); }
    var firstIdx = points.findIndex(function (p) {
      return num(p[1]) !== null;
    });
    var lastIdx = points.length - 1 -
      points.slice().reverse().findIndex(function (p) {
        return num(p[1]) !== null;
      });
    var gapRects = points.map(function (p, i) {
      if (num(p[1]) !== null) { return ""; }
      var gx = x(i), half = (W - L - R) / (points.length - 1) / 2;
      return '<rect class="mini-gap" x="' + (gx - half).toFixed(1) +
        '" y="' + T + '" width="' + (half * 2).toFixed(1) +
        '" height="' + (H - T - B) + '"/>' +
        '<text class="mini-label mini-gap-label" x="' +
        gx.toFixed(1) + '" y="' + (H - 6) +
        '" text-anchor="middle">' + esc(opts.gapLabel || "missing") +
        "</text>";
    }).join("");
    var refLine = ref !== null
      ? '<line class="mini-ref" x1="' + L + '" x2="' + (W - R) +
        '" y1="' + y(ref).toFixed(1) + '" y2="' + y(ref).toFixed(1) +
        '"/><text class="mini-label mini-ref-label" x="' + (L + 4) +
        '" y="' + (T + 2) + '" text-anchor="start">' +
        esc(opts.refLabel || "") + "</text>"
      : "";
    var mark = "";
    if (opts.markIndex !== undefined && opts.markIndex !== null &&
        num(points[opts.markIndex][1]) !== null) {
      var mi = opts.markIndex, mv = num(points[mi][1]);
      mark = '<circle class="mini-mark" cx="' + x(mi).toFixed(1) +
        '" cy="' + y(mv).toFixed(1) + '" r="3.5"/>' +
        '<text class="mini-label mini-mark-label" x="' +
        x(mi).toFixed(1) + '" y="' + (y(mv) + 14).toFixed(1) +
        '" text-anchor="middle">' + esc(opts.markLabel || "") +
        "</text>";
    }
    var lastPoint = '<circle class="' +
      (opts.hollowLast ? "mini-last-hollow" : "mini-last") +
      '" cx="' + x(lastIdx).toFixed(1) + '" cy="' +
      y(num(points[lastIdx][1])).toFixed(1) + '" r="3.5"/>';
    var svg = '<svg class="mini-line" viewBox="0 0 ' + W + " " + H +
      '" aria-hidden="true" focusable="false">' + gapRects +
      refLine +
      '<line class="mini-axis" x1="' + L + '" x2="' + (W - R) +
      '" y1="' + (H - B) + '" y2="' + (H - B) + '"/>' +
      segs.map(function (s) {
        return s.length > 1
          ? '<polyline class="mini-poly" points="' + s.join(" ") + '"/>'
          : '<circle class="mini-last" cx="' + s[0].split(",")[0] +
            '" cy="' + s[0].split(",")[1] + '" r="2.5"/>';
      }).join("") + mark + lastPoint +
      '<text class="mini-label" x="' + (L - 4) + '" y="' +
      (y(Math.max.apply(null, vals)) + 3).toFixed(1) +
      '" text-anchor="end">' +
      esc(fmtValue(Math.max.apply(null, vals), opts.format)) +
      "</text>" +
      '<text class="mini-label" x="' + (L - 4) + '" y="' +
      (y(Math.min.apply(null, vals)) + 3).toFixed(1) +
      '" text-anchor="end">' +
      esc(fmtValue(Math.min.apply(null, vals), opts.format)) +
      "</text>" +
      '<text class="mini-label" x="' + x(firstIdx).toFixed(1) +
      '" y="' + (H - 6) + '" text-anchor="middle">' +
      esc(opts.xLabel ? opts.xLabel(points[firstIdx][0])
                      : points[firstIdx][0]) + "</text>" +
      '<text class="mini-label" x="' + x(lastIdx).toFixed(1) +
      '" y="' + (H - 6) + '" text-anchor="end">' +
      esc(opts.xLabel ? opts.xLabel(points[lastIdx][0])
                      : points[lastIdx][0]) + "</text></svg>";
    return chartFigure(opts.title, opts.aria, svg, opts.caption);
  }

  /* Row labels are plain text (escaped) unless wrapped as
     {html: ...} by a caller that built the markup from escaped
     parts (term-buttons, escaped names). Values are markup the
     caller already escaped. */
  function kvLabel(label) {
    return label && typeof label === "object" ? label.html
                                              : esc(label);
  }
  function kv(rows) {
    return '<table class="kv-table"><tbody>' + rows.map(function (r) {
      if (r[0] === null) {
        return '<tr class="group-row"><td colspan="2">' +
          kvLabel(r[1]) + "</td></tr>";
      }
      return "<tr><td>" + kvLabel(r[0]) + "</td><td>" + r[1] +
        "</td></tr>";
    }).join("") + "</tbody></table>";
  }
  function monthLabel(label) {
    var m = /^(\d{4})-(\d{2})$/.exec(String(label || ""));
    if (!m) { return String(label || ""); }
    var months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul",
                  "Aug", "Sep", "Oct", "Nov", "Dec"];
    return months[Number(m[2]) - 1] + " " + m[1];
  }
  function quarterLabel(label) {
    var m = /^(\d{4})Q([1-4])$/.exec(String(label || ""));
    if (!m) { return String(label || ""); }
    var spans = ["Jan-Mar", "Apr-Jun", "Jul-Sep", "Oct-Dec"];
    return spans[Number(m[2]) - 1] + " " + m[1];
  }
  function moe(v, m, format) {
    if (num(v) === null) { return "not published"; }
    return fmtValue(v, format) +
      (num(m) !== null ? " \u00B1 " + fmtValue(m, format).replace(/\/.*$/, "")
                       : "");
  }
  function periodOf(key) {
    var v = state.data.meta && state.data.meta.vintages;
    return (v && v[key]) ? " (" + v[key] + ")" : "";
  }

  function renderDetail() {
    var loc = state.bySlug[state.selected];
    $("detail-placeholder").hidden = !!loc;
    $("detail-placeholder-head").hidden = !!loc;
    $("detail-body").hidden = !loc;
    $("detail-head").hidden = !loc;
    if (!loc) { renderStats(); return; }
    var meta = metricMeta(state.metric);
    $("detail-name").textContent = loc.name;
    var sub = [loc.type === "city"
      ? termButton("independent-city", "Independent city")
      : esc("County")];
    if (loc.region) { sub.push(esc(loc.region)); }
    if (loc.lwda && loc.lwda.name) { sub.push(esc(loc.lwda.name)); }
    if (loc.msa && loc.msa.name) {
      sub.push(esc(loc.msa.name +
        (loc.msa.va_part ? " (Virginia part)" : "")));
    }
    $("detail-sub").innerHTML = sub.join(" \u00B7 ");
    $("detail-total").textContent = fmtValue(currentValue(loc), meta.format);
    var rank = rankText(loc, state.metric);
    $("detail-hourly").textContent = meta.label +
      (rank ? " \u00B7 " + rank : "");
    $("make-it-link").href =
      "https://enonymous1.github.io/virginia-make-it-map/?locality=" +
      encodeURIComponent(loc.slug);

    var w = loc.workplace || {}, r = loc.residence || {},
        c = loc.commute || {}, a = loc.area || {},
        p = loc.pay_vs_make_it || {}, bea = loc.bea || {};
    var html = '<div class="detail-blocks">';

    /* Jobs located here */
    var sectors = (w.sectors || []).slice().sort(function (x, y) {
      return (num(y.employment) || -1) - (num(x.employment) || -1);
    });
    var sectorRows = sectors.slice(0, 8).map(function (s) {
      return [s.name, s.suppressed
        ? "withheld (privacy)"
        : fmtInt(s.employment) + " jobs \u00B7 " +
          fmtValue(s.weekly_wage, "currency_week")];
    });
    var suppressedCount = num(w.suppressed_sector_count);
    if (suppressedCount === null) {
      suppressedCount = sectors.filter(function (s) {
        return s.suppressed;
      }).length;
    }
    var shares = w.shares || {};
    var hist = (w.history || []).map(function (row) {
      return [String(row[0]), row[1]];
    });
    html += '<div class="detail-block"><h4>Jobs located here' +
      esc(periodOf("qcew")) + "</h4>" +
      stackChart("Who the employers are (share of covered jobs here)",
        ownershipSegments(shares),
        "Place of work, federal job count (QCEW)" +
        periodOf("qcew") + ". Shares of covered jobs located in " +
        loc.name + "; exact shares are in the table below.") +
      kv([
      [{ html: termButton("covered-jobs", "Covered jobs") +
          " located here" }, fmtInt(w.employment)],
      ["Workplaces (establishments)", fmtInt(w.establishments)],
      [{ html: termButton("mean", "Average (mean)") +
          " weekly pay per covered job" },
        fmtValue(w.weekly_wage, "currency_week")],
      ["Average (mean) yearly pay per covered job",
        fmtValue(w.annual_pay, "currency")],
      ["Jobs here per 100 resident workers",
        fmtValue(w.jobs_per_100, "number1")],
      ["Job growth here, 1 / 5 / 10 years",
        [w.growth1, w.growth5, w.growth10].map(function (g) {
          return fmtValue(g, "pct_signed");
        }).join(" / ")],
      [null, "Who the employers are (share of jobs)"],
      ["Federal", fmtValue(shares.federal, "pct")],
      ["State government", fmtValue(shares.state, "pct")],
      ["Local government", fmtValue(shares.local, "pct")],
      ["Private", fmtValue(shares.private, "pct")],
      [null, "Largest private industries (jobs \u00B7 average weekly pay)"]
    ].concat(sectorRows).concat([
      [{ html: "Industries " +
          termButton("suppressed", "withheld for privacy") },
        suppressedCount + " of " + (num(w.sector_count) || 20) +
        " industries withheld \u2014 a withheld industry could be " +
        "larger than some shown, so industries are not ranked " +
        "where figures are missing"],
      w.quarterly ? ["Latest quarter (" +
        quarterLabel(w.quarterly.label) + ", vs a year earlier)",
        fmtInt(w.quarterly.employment) + " jobs \u00B7 " +
        fmtValue(w.quarterly.weekly_wage, "currency_week") +
        " \u00B7 jobs " + fmtValue(w.quarterly.oty_emp_pct, "pct_signed") +
        ", pay " + fmtValue(w.quarterly.oty_wage_pct, "pct_signed") +
        " vs a year earlier"] : ["Latest quarter", "\u2014"],
      w.cbp ? ["Jobs at large employers (500+ employees)" +
        (w.cbp.year ? " (" + w.cbp.year + ", private employers)" : ""),
        (num(w.cbp.employment_500plus_share) !== null
          ? fmtValue(w.cbp.employment_500plus_share, "pct")
          : (num(w.cbp.employment_500plus_share_min) === null ||
             num(w.cbp.employment_500plus_share_max) === null ||
             w.cbp.employment_500plus_share_max -
               w.cbp.employment_500plus_share_min >= 50)
            ? "Not published \u2014 the data only bounds this " +
              "share too loosely to be useful."
            : "Somewhere between " +
            fmtValue(w.cbp.employment_500plus_share_min, "pct") +
            " and " +
            fmtValue(w.cbp.employment_500plus_share_max, "pct") +
            " \u2014 the exact share is not published.") +
        (num(w.cbp.establishments) !== null
          ? " \u00B7 " + fmtInt(w.cbp.establishments) + " workplaces"
          : "")] : ["Jobs at large employers (500+ employees)",
                      "\u2014"]
    ])) +
    sectorChart(loc, w) +
    growthChart(loc, w) +
    miniLineChart({
      title: "Covered jobs located here over time",
      points: hist, format: "count",
      markIndex: hist.map(function (row) { return row[0]; })
        .indexOf("2020"),
      markLabel: "2020 trough",
      aria: "Covered jobs located in " + loc.name + ": " +
        (hist.length ? hist[0][0] + " " + fmtInt(hist[0][1]) +
          " to " + hist[hist.length - 1][0] + " " +
          fmtInt(hist[hist.length - 1][1]) : "") +
        ". 2020, the pandemic trough year, is marked. " +
        "Yearly averages, federal job count (QCEW), place " +
        "of work; the axis is zoomed to the range shown.",
      caption: "Yearly average covered jobs located in " +
        loc.name + " (federal job count, QCEW). 2020, the " +
        "pandemic trough year, is marked; the axis is zoomed " +
        "to the labeled range, not zero, so swings look " +
        "larger than their share of all jobs."
    }) +
    '<p class="cite-line">Place of work, federal job count ' +
    "(QCEW). Average (mean) pay includes part-time jobs and " +
    "bonuses; it is not the typical job.</p></div>";

    /* Workers who live here */
    var latest = r.unemp_latest || {};
    var lausPts = (r.laus_recent || []).map(function (row) {
      return [String(row[0]), row[1]];
    });
    var mix = (r.industry_mix || []).slice()
      .sort(function (x, y) { return (num(y.share) || 0) - (num(x.share) || 0); })
      .slice(0, 6)
      .map(function (m) { return [m.name, fmtValue(m.share, "pct")]; });
    html += '<div class="detail-block"><h4>Workers who live here' +
      esc(periodOf("laus")) + "</h4>" + kv([
      [{ html: "Resident " +
          termButton("labor-force", "labor force") +
          " (working or looking for work)" }, fmtInt(r.labor_force)],
      ["Unemployment, yearly average" +
        (r.unemp_annual_label ? " (" + r.unemp_annual_label + ")" : ""),
        fmtValue(r.unemp_annual, "pct")],
      ["Unemployment, latest month" +
        (latest.label ? " (" + monthLabel(latest.label) +
          (latest.preliminary
            ? ", preliminary \u2014 will be revised" : "") + ")" : ""),
        fmtValue(latest.rate, "pct") + " \u2014 " +
        termButton("seasonally-adjusted", "not seasonally adjusted")],
      ["Change from a year ago",
        num(r.unemp_yoy_change) === null
          ? "unavailable (missing month, not filled in)"
          : fmtValue(r.unemp_yoy_change, "pp_signed")],
      [{ html: termButton("median", "Median") +
          " earnings, all resident workers" +
          esc(periodOf("acs")) + " \u00B1 " +
          termButton("margin-of-error", "margin of error") },
        moe(r.median_earnings, r.median_earnings_moe, "currency")],
      ["Typical pay, full-time year-round workers " +
        "(men / women who live here)",
        moe(r.ftyr_male, r.ftyr_male_moe, "currency") + " / " +
        moe(r.ftyr_female, r.ftyr_female_moe, "currency")],
      ["Share of adults working or looking for work (residents)",
        moe(r.lfpr, r.lfpr_moe, "pct")],
      ["Bachelor\u2019s degree or higher (residents)",
        moe(r.ba_plus,
            r.ba_plus_moe !== undefined ? r.ba_plus_moe : r.ba_moe,
            "pct")],
      ["Work from home (residents)",
        moe(r.wfh_share,
            r.wfh_moe !== undefined ? r.wfh_moe : r.wfh_share_moe,
            "pct")],
      ["Average commute (residents)",
        moe(r.mean_commute_min,
            r.mean_commute_moe !== undefined ? r.mean_commute_moe
              : r.mean_commute_min_moe,
            "minutes")],
      ["Typical (median) household income (residents)",
        moe(r.hh_income, r.hh_income_moe, "currency")],
      ["Survey unemployment (ACS \u2014 different method, " +
        "do not compare with the rate above)",
        moe(r.acs_unemp_rate, r.acs_unemp_moe, "pct")]
    ].concat(mix.length
      ? [[null, "Industries residents work in (largest shares)"]]
          .concat(mix)
      : [])) +
    hbarChart("Industries residents work in (share of resident workers)",
      industryRows(r.industry_mix),
      "Place of residence: shares of workers who live in " +
      loc.name + ", wherever their job is (resident survey, ACS" +
      periodOf("acs") + ") \u2014 not shares of jobs located here.") +
    miniLineChart({
      title: "Monthly unemployment rate (residents), " +
        "last 36 months",
      points: lausPts, format: "pct",
      refValue: r.unemp_annual,
      refLabel: "2025 yearly average " +
        fmtValue(r.unemp_annual, "pct"),
      gapLabel: "Oct 2025 missing",
      hollowLast: !!latest.preliminary,
      xLabel: monthLabel,
      aria: "Monthly unemployment rate for residents of " +
        loc.name + ", last 36 months" +
        (lausPts.length ? ", " + monthLabel(lausPts[0][0]) +
          " " + fmtValue(lausPts[0][1], "pct") + " to " +
          monthLabel(lausPts[lausPts.length - 1][0]) + " " +
          fmtValue(lausPts[lausPts.length - 1][1], "pct") : "") +
        ". Dashed line: 2025 yearly average " +
        fmtValue(r.unemp_annual, "pct") +
        ". Shaded gap: October 2025 missing (federal " +
        "government shutdown), not filled in. Latest month " +
        "is preliminary (hollow point) and will be revised. " +
        "Not seasonally adjusted.",
      caption: "Monthly rate for people who live in " + loc.name +
        " (LAUS), not seasonally adjusted \u2014 not corrected " +
        "for normal seasonal swings, so compare with the same " +
        "month a year ago, not last month. Dashed line: 2025 " +
        "yearly average. Shaded gap: Oct 2025 missing. Hollow " +
        "last point: preliminary, will be revised."
    }) +
    '<p class="cite-line">Place of residence. Survey (ACS) ' +
    "figures combine five years and carry margins of error " +
    "where shown (\u00B1). Full-time year-round means 35+ hours " +
    "a week, 50+ weeks a year.</p></div>";

    /* Commute */
    function flowRows(list) {
      return (list || []).slice(0, 5).map(function (d) {
        return [d.name + (d.state && d.state !== "VA"
                  ? ", " + d.state : ""),
                fmtInt(d.count) + " (" + fmtValue(d.share, "pct") + ")"];
      });
    }
    html += '<div class="detail-block"><h4>Commute' +
      esc(periodOf("lodes")) + "</h4>" + kv([
      ["Residents with jobs", fmtInt(c.resident_jobs)],
      ["Jobs located here (Census job flows)",
        fmtInt(c.workplace_jobs)],
      ["Residents working in home locality",
        fmtValue(c.in_locality_share, "pct")],
      ["Residents working in Virginia", fmtValue(c.in_state_share, "pct")],
      ["High-pay job gap: residents vs jobs here " +
        "(share of jobs paying over $3,333/month)",
        fmtValue(c.wage_tier_gap_pp, "pp_signed") +
        " \u00B7 resident " + fmtValue(c.resident_top_tier_share, "pct") +
        " vs workplace " + fmtValue(c.workplace_top_tier_share, "pct")],
      [null, "Top work destinations for residents"]
    ].concat(flowRows(c.destinations)).concat([
      [null, "Top origins of workers here"]
    ]).concat(flowRows(c.origins))) +
    stackChart("Where residents' jobs are", commuteSegments(c),
      "Census job flows (LODES)" + periodOf("lodes") +
      ": jobs, not people; self-employment excluded. Shares " +
      "are out of all resident job-holders in " + loc.name + ".") +
    hbarChart("Top work destinations for residents",
      destinationRows(c),
      "Share of resident job-holders by where the job sits; " +
      "\u201Call other places\u201D is everyone outside the top " +
      "five, so the shares add to 100%. Jobs, not people; " +
      "self-employment excluded (Census job flows, LODES" +
      periodOf("lodes") + ").") +
    wageTierChart(loc, c) +
    '<p class="cite-line">Census job flows (LODES): jobs, not ' +
    "people; self-employment excluded; this layer runs older " +
    "than the pay layers. Shares are out of all resident " +
    "job-holders. The top pay tier is jobs paying more than " +
    "$3,333 a month.</p></div>";

    /* Area & future */
    var lwdaName = loc.lwda ? loc.lwda.name : "workforce area";
    var msaName = loc.msa ? loc.msa.name +
      (loc.msa.va_part ? " (Virginia part)" : "") : "metro/nonmetro area";
    var topGrowth = (a.top_growth || []).slice(0, 5).map(function (t) {
      return [t.title, fmtValue(t.change_pct, "pct_signed") +
        (num(t.annual_openings) !== null
          ? " \u00B7 " + fmtInt(t.annual_openings) + " openings/year"
          : " \u00B7 openings not published")];
    });
    html += '<div class="detail-block"><h4>Your wider region ' +
      "&amp; outlook</h4>" + kv([
      [{ html: "Typical (median) pay, all occupations \u2014 " +
          esc(lwdaName) + " (" +
          termButton("lwda", "workforce region") + ")" },
        fmtValue(a.lwda_median_wage, "currency")],
      ["Typical (median) pay, all occupations \u2014 " + msaName +
        " (metro/nonmetro area)",
        fmtValue(a.msa_median_wage, "currency")],
      ["Projected job growth \u2014 " + lwdaName,
        fmtValue(a.proj_growth_pct, "pct_signed")],
      [{ html: "Yearly openings per 1,000 jobs \u2014 " +
          esc(lwdaName) + " (broad-group total; most openings are " +
          termButton("replacements", "replacements") + ")" },
        fmtValue(a.openings_per_1000, "number1")]
    ].concat(topGrowth.length
      ? [[null, "Fastest-growing occupations projected in " +
          lwdaName]].concat(topGrowth) : [])) +
    openingsChart(loc, lwdaName,
      (areaOf(loc, "lwda") || {}).openings,
      ((state.data.meta || {}).state || {}).openings) +
    '<p class="cite-line">Region figures, not ' + esc(loc.name) +
    " figures. Most openings replace people who leave an " +
    "occupation; only some are brand-new jobs. Openings by " +
    "detailed occupation and region are not published in " +
    "downloadable form; growth and broad-group/top-list openings " +
    "are shown as published.</p></div>";

    /* Pay vs budget: two ratios, never blended. */
    html += '<div class="detail-block"><h4>Pay compared with a ' +
      "basic one-adult budget</h4>" +
      '<p class="cite-line">How to read the ratios: 1.00\u00D7 ' +
      "means pay exactly equals the budget; 0.79\u00D7 means pay " +
      "covers 79% of it.</p>" +
      dumbbellChart(loc, p, w.annual_pay, a.lwda_median_wage,
                    lwdaName) +
      '<div class="ratio-card"><span class="ratio-value">' +
      fmtValue(p.ratio_qcew_mean, "ratio") + "</span>" +
      "<p><strong>Average pay per job located here vs. one-adult " +
      "budget</strong> \u2014 average (" +
      termButton("mean", "mean") + ") yearly pay per covered job " +
      "(federal job count, QCEW, " +
      esc(String((state.data.meta.vintages || {}).qcew || "latest")) +
      ", place of work, includes part-time jobs and bonuses) " +
      "\u00F7 " + termButton("epi-budget", "EPI one-adult budget") +
      " for " + esc(loc.name) +
      ". A mean, not the typical job.</p></div>" +
      '<div class="ratio-card"><span class="ratio-value">' +
      fmtValue(p.ratio_oews_median, "ratio") + "</span>" +
      "<p><strong>Typical pay in the surrounding region vs. " +
      "one-adult budget</strong> \u2014 typical (" +
      termButton("median", "median") + ") yearly pay, all " +
      "occupations, " + esc(lwdaName) + " (pay by occupation, " +
      "OEWS, " +
      esc(String((state.data.meta.vintages || {}).oews || "latest")) +
      ") \u00F7 EPI one-adult budget for " + esc(loc.name) +
      ". The pay figure is for the region, not " + esc(loc.name) +
      " alone.</p></div>" +
      kv([[{ html: termButton("epi-budget",
              "EPI one-adult budget") + " here" },
            fmtValue(p.epi_budget, "currency")]]) +
      '<p class="cite-line">The budget is what one adult needs ' +
      "to earn here for a modest but adequate living \u2014 " +
      "housing, food, transport, health care, taxes; no savings, " +
      "no childcare.</p>" +
      '<p class="cite-line">Two ratios, never blended, and neither ' +
      "answers \u201Ccan a worker afford to live here\u201D on its own. " +
      "Budget: Economic Policy Institute. 2026. Family Budget " +
      "Calculator (CC BY-NC-SA 4.0).</p></div>";

    /* BEA combined area */
    var beaName = bea.name || (loc.bea && loc.bea.name) || "combined area";
    var members = loc.bea && num(loc.bea.member_count);
    html += '<div class="detail-block"><h4>Where residents\u2019 ' +
      "income comes from (Bureau of Economic Analysis, BEA, area)</h4>" + kv([
      [{ html: termButton("bea", "Combined area") },
        esc(beaName) + (members && members > 1
          ? " (" + members + " localities combined and reported " +
            "together)" : "")],
      [{ html: termButton("per-capita", "Per-capita") +
          " personal income (average per person)" },
        fmtValue(bea.per_capita_pi, "currency")],
      [{ html: "From government programs (" +
          termButton("transfer-receipts", "transfer receipts") +
          "), share of personal income" },
        fmtValue(bea.transfer_share, "pct")],
      ["Self-employment & small-business income (proprietors), share",
        fmtValue(bea.proprietors_share, "pct")],
      ["Net earnings share", fmtValue(bea.net_earnings_share, "pct")],
      ["Residence adjustment (positive means residents earn more " +
        "outside the area than outsiders earn inside it)",
        num(bea.residence_adjustment) === null ? "\u2014"
          : (bea.residence_adjustment < 0 ? "-\u2009$" : "$") +
            Math.abs(Math.round(bea.residence_adjustment))
              .toLocaleString("en-US")]
      ]) +
      beaChart(bea) +
      '<p class="cite-line">Combined-area figure (Bureau of ' +
      "Economic Analysis, BEA)" +
      esc(periodOf("bea")) + " \u2014 named as published, never split " +
      "into a " + esc(loc.name) + "-only figure.</p></div>";

    html += "</div>";
    $("detail-blocks").innerHTML = html;
  }

  function renderStats() {
    var s = (state.data.meta && state.data.meta.state) || {};
    var v = (state.data.meta && state.data.meta.vintages) || {};
    var stats = [
      [fmtValue(s.weekly_wage, "currency_week"),
       "statewide average weekly pay, per covered job (mean)" +
       (v.qcew ? " (" + v.qcew + ")" : "")],
      [fmtInt(s.employment), "covered jobs located in Virginia"],
      [fmtValue(s.unemp_annual, "pct"),
       "statewide unemployment, yearly average" +
       (v.laus ? " (" + v.laus + ")" : "")],
      [fmtValue(s.median_wage_oews, "currency"),
       "statewide typical (median) pay, all occupations (OEWS" +
       (v.oews ? ", " + v.oews : "") + ")"],
      [fmtValue(s.median_earnings_acs, "currency"),
       "typical (median) earnings, Virginia resident workers (ACS" +
       (v.acs ? ", " + v.acs : "") + ")"]
    ].filter(function (row) { return row[0] !== "\u2014" &&
                                     row[0] !== "not published"; });
    $("stat-strip").innerHTML = stats.map(function (row) {
      return '<div class="stat"><b>' + esc(row[0]) + "</b><span>" +
        esc(row[1]) + "</span></div>";
    }).join("");
  }

  function renderCompare() {
    var a = state.bySlug[state.compareA], b = state.bySlug[state.compareB];
    var table = $("compare-table");
    if (!a || !b) {
      renderCompareChart(null, null);
      table.querySelector("thead").innerHTML = "";
      table.querySelector("tbody").innerHTML = "";
      $("compare-caption").textContent = (a || b)
        ? "Pick a second locality to compare with " +
          (a || b).name + "."
        : "Pick two localities to compare.";
      return;
    }
    /* [label, counted-where, valueFn] — printed on every row. */
    function m(id) {
      var meta = metricMeta(id);
      return [meta.label, meta.basis + (meta.period
                ? ", " + meta.period : ""),
              function (loc) {
                var v = id === "area_median_wage"
                  ? (function () {
                      var ar = areaOf(loc, state.areaSystem);
                      return ar ? num(ar.median_wage) : null;
                    })()
                  : num(get(loc.metrics, id));
                var rank = rankText(loc, id);
                return fmtValue(v, meta.format) +
                  (rank ? " (" + rank + ")" : "");
              }];
    }
    var rows = METRIC_ORDER.map(m).concat([
      ["Covered jobs located here",
        "Place of work (federal job count, QCEW)",
        function (l) { return fmtInt(get(l.workplace, "employment")); }],
      ["Resident labor force (working or looking for work)",
        "Place of residence (resident labor force, LAUS)",
        function (l) { return fmtInt(get(l.residence, "labor_force")); }],
      ["Typical (median) earnings \u00B1 margin of error",
        "Place of residence (resident survey, ACS)",
        function (l) {
          var r = l.residence || {};
          return moe(r.median_earnings, r.median_earnings_moe, "currency");
        }],
      ["Top work destination for residents",
        "Residence \u2192 workplace (Census job flows, LODES)",
        function (l) {
          var d = get(l.commute, "destinations");
          return d && d[0] ? d[0].name + " (" +
            fmtValue(d[0].share, "pct") + ")" : "\u2014";
        }],
      ["High-pay job gap (jobs over $3,333/month)",
        "Residence vs workplace (Census job flows, LODES)",
        function (l) {
          return fmtValue(get(l.commute, "wage_tier_gap_pp"), "pp_signed");
        }],
      ["Workforce region (LWDA = Local Workforce Development Area)", "Region",
        function (l) { return l.lwda ? l.lwda.name : "\u2014"; }],
      ["Metro/nonmetro area", "Region",
        function (l) {
          return l.msa ? l.msa.name +
            (l.msa.va_part ? " (Virginia part)" : "") : "\u2014";
        }],
      ["Typical (median) pay, workforce region",
        "Region (pay by occupation, OEWS)",
        function (l) {
          return fmtValue(get(l.area, "lwda_median_wage"), "currency");
        }],
      ["Typical (median) pay, metro/nonmetro area",
        "Region (pay by occupation, OEWS)",
        function (l) {
          return fmtValue(get(l.area, "msa_median_wage"), "currency");
        }],
      ["Economic Policy Institute (EPI) one-adult budget", "Residence locality (EPI budget)",
        function (l) {
          return fmtValue(get(l.pay_vs_make_it, "epi_budget"), "currency");
        }],
      ["Pay ratio: average pay per local job \u00F7 budget",
        "Place of work \u00F7 residence budget (mean pay \u00F7 EPI budget)",
        function (l) {
          return fmtValue(get(l.pay_vs_make_it, "ratio_qcew_mean"), "ratio");
        }],
      ["Pay ratio: region typical pay \u00F7 budget",
        "Region \u00F7 residence budget (median pay \u00F7 EPI budget)",
        function (l) {
          return fmtValue(get(l.pay_vs_make_it, "ratio_oews_median"), "ratio");
        }],
      ["Combined income area (Bureau of Economic Analysis, BEA)", "Combined area (BEA)",
        function (l) { return get(l.bea, "name") ||
          (l.bea && l.bea.name) || "\u2014"; }],
      ["Per-capita personal income (average per person)",
        "Combined area (BEA)",
        function (l) {
          return fmtValue(get(l.bea, "per_capita_pi"), "currency");
        }],
      ["From government programs (transfer receipts), share",
        "Combined area (BEA)",
        function (l) {
          return fmtValue(get(l.bea, "transfer_share"), "pct");
        }]
    ]);
    table.querySelector("thead").innerHTML =
      "<tr><th>Measure</th><th>Counted where</th><th>" +
      esc(a.name) +
      "</th><th>" + esc(b.name) + "</th></tr>";
    table.querySelector("tbody").innerHTML = rows.map(function (row) {
      return "<tr><td>" + esc(row[0]) + '</td><td class="basis-cell">' +
        esc(row[1]) + "</td><td>" + esc(row[2](a)) + "</td><td>" +
        esc(row[2](b)) + "</td></tr>";
    }).join("");
    $("compare-caption").textContent = a.name + " vs " + b.name +
      " \u2014 every row says where it is counted, and ranks say " +
      "what they are out of \u2014 133 localities, or 14/15 " +
      "regions for region measures.";
    renderCompareChart(a, b);
  }

  function renderExplainers() {
    var meta = state.data.meta || {};
    var v = meta.vintages || {};
    /* [key, source name, plain freshness label] */
    var order = [["qcew",
        "U.S. Bureau of Labor Statistics (BLS) Quarterly Census " +
        "of Employment and Wages (QCEW) \u2014 covered jobs and " +
        "average pay (place of work)", "jobs & pay"],
      ["laus", "BLS Local Area Unemployment Statistics (LAUS) " +
        "\u2014 resident labor force and unemployment",
        "unemployment"],
      ["acs", "Census American Community Survey (ACS) 5-year " +
        "\u2014 resident earnings and characteristics",
        "resident survey"],
      ["lodes", "Census job flows (Longitudinal Employer-" +
        "Household Dynamics Origin-Destination Employment " +
        "Statistics, LODES) \u2014 commuting", "commute flows"],
      ["oews", "BLS Occupational Employment and Wage Statistics " +
        "(OEWS) via Virginia Works \u2014 pay by occupation and " +
        "region", "occupation pay"],
      ["projections", "Virginia Works projections \u2014 growth " +
        "and published openings", "projections"],
      ["bea", "Bureau of Economic Analysis (BEA) \u2014 " +
        "combined-area personal income", "income"],
      ["cbp", "Census County Business Patterns (CBP) \u2014 " +
        "workplace size", "workplace size"],
      ["epi", "Economic Policy Institute (EPI). 2026. Family Budget " +
        "Calculator \u2014 one-adult budgets (CC BY-NC-SA 4.0)",
        "one-adult budget"]];
    var items = order.filter(function (o) { return v[o[0]]; })
      .map(function (o) {
        return "<li><strong>" + esc(o[1]) + "</strong> \u2014 " +
          "data period " + esc(String(v[o[0]])) + "</li>";
      });
    items.push("<li><strong>Census TIGER/Line primary roads " +
      "(2025)</strong> \u2014 interstate and U.S. routes shown " +
      "for orientation only; no figure is derived from roads. " +
      "Simplified and clipped to the drawn geography; " +
      "public domain with acknowledgment.</li>");
    if (meta.generated) {
      items.push("<li>Site data generated " + esc(String(meta.generated)) +
        "; per-source URLs, hashes, and licenses are in " +
        '<a href="data/source_metadata.json">source_metadata.json</a> ' +
        "and data/NOTICE.</li>");
    }
    $("source-list").innerHTML = items.join("") ||
      "<li>Source data periods load with the data build " +
      "metadata.</li>";
    var parts = order.filter(function (o) { return v[o[0]]; })
      .map(function (o) { return o[2] + " " + v[o[0]]; });
    $("freshness-line").textContent = parts.length
      ? "Data periods: " + parts.join(" \u00B7 ") +
        ". Descriptive only \u2014 not a job board."
      : "Descriptive only \u2014 not a job board.";

    /* Worked example injected from site_data (Spotsylvania /
       Arlington when present), never hand-typed derived values. */
    var ex = ["spotsylvania-county", "arlington-county"]
      .map(function (s) { return state.bySlug[s]; }).filter(Boolean);
    if (!ex.length) {
      $("disagreement-example").innerHTML =
        "<p>The worked example appears here once locality data loads.</p>";
      return;
    }
    $("disagreement-example").innerHTML =
      '<div class="table-scroll"><table class="data-table">' +
      "<caption>Worked example, computed from the same data as the " +
      "map: average (mean) pay per job located in the locality, " +
      "typical (median) pay in its workforce region, typical " +
      "earnings of its residents, and the two pay-vs-budget " +
      "ratios.</caption><thead><tr><th>Locality</th>" +
      "<th>Average pay per local job, mean (federal job count, QCEW)</th>" +
      "<th>Region typical pay, median (pay by occupation, OEWS, named region)</th>" +
      "<th>Resident typical earnings, median (resident survey, ACS)</th>" +
      "<th>Ratio: average \u00F7 budget</th>" +
      "<th>Ratio: region typical \u00F7 budget</th></tr></thead>" +
      "<tbody>" +
      ex.map(function (loc) {
        return "<tr><td>" + esc(loc.name) + "</td><td>" +
          fmtValue(get(loc.workplace, "annual_pay"), "currency") +
          "</td><td>" +
          fmtValue(get(loc.area, "lwda_median_wage"), "currency") +
          (loc.lwda ? " (" + esc(loc.lwda.name) + ")" : "") +
          "</td><td>" +
          fmtValue(get(loc.residence, "median_earnings"), "currency") +
          "</td><td>" +
          fmtValue(get(loc.pay_vs_make_it, "ratio_qcew_mean"), "ratio") +
          "</td><td>" +
          fmtValue(get(loc.pay_vs_make_it, "ratio_oews_median"), "ratio") +
          "</td></tr>";
      }).join("") + "</tbody></table></div>";
  }

  function refresh() {
    paintMap(); renderDetail(); renderCompare(); syncUrl();
    document.querySelectorAll("#locality-index button")
      .forEach(function (btn) {
        btn.classList.toggle("selected",
          btn.dataset.slug === state.selected);
      });
    syncClearButton();
  }
  function setRoving(slug) {
    Object.keys(state.paths).forEach(function (s) {
      state.paths[s].setAttribute("tabindex", s === slug ? "0" : "-1");
    });
  }
  function syncClearButton() {
    var btn = $("locality-clear");
    if (!btn) { return; }
    btn.hidden = !(state.selected || $("locality-search").value);
  }
  function select(slug, focusDetail) {
    state.selected = slug;
    var sorted = state.data.localities.slice().sort(function (x, y) {
      return x.name.localeCompare(y.name);
    });
    setRoving(slug || sorted[0].slug);
    refresh();
    var input = $("locality-search");
    if (slug && state.bySlug[slug]) {
      input.value = state.bySlug[slug].name;
      $("detail-live").textContent =
        valueLabel(state.bySlug[slug]) + ". Detail panel updated.";
    } else {
      input.value = "";
      $("detail-live").textContent =
        "Selection cleared. Showing the statewide summary.";
    }
    syncClearButton();
    if (!slug) { return; }
    var card = $("detail-card");
    var rect = card.getBoundingClientRect();
    var reduced = window.matchMedia(
      "(prefers-reduced-motion: reduce)").matches;
    if (focusDetail) {
      card.scrollIntoView({ behavior: reduced ? "auto" : "smooth",
                            block: "start" });
      $("detail-name").focus({ preventScroll: true });
    } else if (rect.top > window.innerHeight || rect.bottom < 0) {
      card.scrollIntoView({ behavior: reduced ? "auto" : "smooth",
                            block: "nearest" });
    }
  }

  /* Pan/zoom (sibling pattern): plain wheel/touch scrolls the
     page; Ctrl-wheel and pinch zoom; drag pans when zoomed. */
  function attachZoom(svg, viewKey, onTap, onChange) {
    var W = state.viewBox[0], H = state.viewBox[1];
    function apply() {
      svg.setAttribute("viewBox", state[viewKey].join(" "));
      /* Zoomed: one-finger drag pans the map (touch-action none).
         At reset, plain touch scrolls the page again (pan-y). */
      svg.style.touchAction = state[viewKey][2] < W ? "none" : "pan-y";
      if (onChange) { onChange(); }
    }
    function zoom(factor, cx, cy) {
      var v = state[viewKey].slice();
      var w = Math.min(W, Math.max(120, v[2] * factor));
      var h = w * H / W;
      cx = cx === undefined ? v[0] + v[2] / 2 : cx;
      cy = cy === undefined ? v[1] + v[3] / 2 : cy;
      v[0] = Math.max(0, Math.min(W - w, cx - (cx - v[0]) * w / v[2]));
      v[1] = Math.max(0, Math.min(H - h, cy - (cy - v[1]) * h / v[3]));
      state[viewKey] = [v[0], v[1], w, h];
      apply();
    }
    svg.addEventListener("wheel", function (e) {
      if (!e.ctrlKey) { return; } /* plain wheel scrolls the page */
      e.preventDefault();
      var rect = svg.getBoundingClientRect();
      var cx = state[viewKey][0] +
        (e.clientX - rect.left) / rect.width * state[viewKey][2];
      var cy = state[viewKey][1] +
        (e.clientY - rect.top) / rect.height * state[viewKey][3];
      zoom(e.deltaY < 0 ? 0.8 : 1.25, cx, cy);
    }, { passive: false });
    var pointers = {}, drag = null, pinch = null;
    function suppressNextClick() {
      svg.addEventListener("click", function (clickEvent) {
        clickEvent.stopPropagation();
        clickEvent.preventDefault();
      }, { capture: true, once: true });
    }
    svg.addEventListener("pointerdown", function (e) {
      pointers[e.pointerId] = [e.clientX, e.clientY];
      try { svg.setPointerCapture(e.pointerId); } catch (err) { /* noop */ }
      var pts = Object.values(pointers);
      if (pts.length === 2) {
        pinch = Math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]);
        if (drag) { drag.moved = true; }
      } else if (pts.length === 1) {
        drag = { x: e.clientX, y: e.clientY,
                 view: state[viewKey].slice(), moved: false,
                 slug: (e.target.dataset && e.target.dataset.slug) || null };
      }
    });
    svg.addEventListener("pointermove", function (e) {
      if (!pointers[e.pointerId]) { return; }
      pointers[e.pointerId] = [e.clientX, e.clientY];
      var pts = Object.values(pointers);
      if (pts.length === 2 && pinch) {
        var d = Math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]);
        if (d > 0) { zoom(pinch / d); pinch = d; }
        return;
      }
      if (!drag) { return; }
      if (Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 4) {
        drag.moved = true;
      }
      if (state[viewKey][2] >= W) { return; }
      var rect = svg.getBoundingClientRect();
      var dx = (e.clientX - drag.x) / rect.width * drag.view[2];
      var dy = (e.clientY - drag.y) / rect.height * drag.view[3];
      state[viewKey] = [
        Math.max(0, Math.min(W - drag.view[2], drag.view[0] - dx)),
        Math.max(0, Math.min(H - drag.view[3], drag.view[1] - dy)),
        drag.view[2], drag.view[3]
      ];
      apply();
    });
    function endPointer(e, cancelled) {
      var wasPinch = pinch !== null;
      delete pointers[e.pointerId];
      if (Object.keys(pointers).length < 2) { pinch = null; }
      if (!cancelled && !wasPinch && drag && !drag.moved && drag.slug &&
          onTap) {
        onTap(drag.slug);
      } else if (!cancelled && drag && (drag.moved || wasPinch)) {
        suppressNextClick();
      }
      if (!Object.keys(pointers).length) { drag = null; pinch = null; }
      try { svg.releasePointerCapture(e.pointerId); }
      catch (err) { /* released */ }
    }
    svg.addEventListener("pointerup", function (e) { endPointer(e, false); });
    svg.addEventListener("pointercancel", function (e) {
      endPointer(e, true);
    });
    return { zoom: zoom, reset: function () {
      state[viewKey] = [0, 0, W, H]; apply();
    } };
  }

  function buildMap(pathsData, ghostData) {
    var svg = $("va-map");
    var ns = "http://www.w3.org/2000/svg";
    if (pathsData.view_box) { state.viewBox = pathsData.view_box; }
    state.view = [0, 0, state.viewBox[0], state.viewBox[1]];
    svg.setAttribute("viewBox", state.view.join(" "));
    state.pathRows = pathsData.rows || [];
    state.bboxes = {};
    var sorted = state.data.localities.slice().sort(function (x, y) {
      return x.name.localeCompare(y.name);
    });
    /* Ghost ring first (under Virginia), muted grey. */
    var ghostByFips = {};
    (state.data.ghost || []).forEach(function (g) {
      ghostByFips[String(g.fips)] = g;
    });
    if (ghostData && ghostData.rows) {
      ghostData.rows.forEach(function (row) {
        /* row: [fips, name, state, d, bbox] */
        var p = document.createElementNS(ns, "path");
        p.setAttribute("d", row[3]);
        p.setAttribute("class", "ghost");
        p.dataset.ghostFips = row[0];
        p.dataset.ghostName = row[1];
        p.dataset.ghostState = row[2];
        p.setAttribute("tabindex", "-1");
        p.setAttribute("role", "img");
        svg.appendChild(p);
        state.ghostPaths.push(p);
      });
    }
    state.ghostByFips = ghostByFips;
    var markerLayer = document.createElementNS(ns, "g");
    markerLayer.setAttribute("id", "tiny-markers");
    state.pathRows.forEach(function (row) {
      var slug = row[0], bbox = row[2];
      if (bbox) { state.bboxes[slug] = bbox; }
      var p = document.createElementNS(ns, "path");
      p.setAttribute("d", row[1]);
      p.setAttribute("class", "locality");
      p.dataset.slug = slug;
      p.setAttribute("tabindex",
        slug === (state.selected || sorted[0].slug) ? "0" : "-1");
      p.setAttribute("role", "button");
      svg.appendChild(p);
      state.paths[slug] = p;
      /* Displaced marker for tiny independent cities whose path is
         only a few pixels wide (no sibling pattern existed). */
      if (bbox && (bbox[2] - bbox[0] < 9 || bbox[3] - bbox[1] < 9)) {
        var c = document.createElementNS(ns, "circle");
        c.setAttribute("cx", ((bbox[0] + bbox[2]) / 2).toFixed(1));
        c.setAttribute("cy", ((bbox[1] + bbox[3]) / 2).toFixed(1));
        c.setAttribute("r", "4.5");
        c.setAttribute("class", "tiny-marker");
        c.dataset.slug = slug;
        c.setAttribute("aria-hidden", "true");
        markerLayer.appendChild(c);
        state.markers[slug] = c;
      }
    });
    svg.appendChild(markerLayer);
    /* Orientation layer over the ghost ring and localities:
       U.S. routes (deep zoom), interstates, locality labels,
       area labels, shields. Every layer is pointer-events none
       (CSS) so clicks/hover still hit the locality beneath. */
    var roadLayer = document.createElementNS(ns, "g");
    roadLayer.setAttribute("id", "road-layer");
    roadLayer.setAttribute("aria-hidden", "true");
    var usLayer = document.createElementNS(ns, "g");
    usLayer.setAttribute("id", "us-road-layer");
    roadLayer.appendChild(usLayer);
    var interstateLayer = document.createElementNS(ns, "g");
    interstateLayer.setAttribute("id", "interstate-layer");
    roadLayer.appendChild(interstateLayer);
    svg.appendChild(roadLayer);
    var localityLabelLayer = document.createElementNS(ns, "g");
    localityLabelLayer.setAttribute("id", "locality-labels");
    localityLabelLayer.setAttribute("aria-hidden", "true");
    svg.appendChild(localityLabelLayer);
    var labelLayer = document.createElementNS(ns, "g");
    labelLayer.setAttribute("id", "area-labels");
    labelLayer.setAttribute("aria-hidden", "true");
    svg.appendChild(labelLayer);
    var shieldLayer = document.createElementNS(ns, "g");
    shieldLayer.setAttribute("id", "shield-layer");
    shieldLayer.setAttribute("aria-hidden", "true");
    svg.appendChild(shieldLayer);

    var tooltip = $("map-tooltip");
    function ghostLabel(p) {
      var g = ghostByFips[String(p.dataset.ghostFips)] || {};
      var name = (g.name || p.dataset.ghostName) + ", " +
        (g.state || p.dataset.ghostState);
      if (!GHOST_VALUE_METRICS[state.metric]) {
        return name + " \u2014 outside Virginia, context only " +
          "(no value on this layer)";
      }
      var meta = metricMeta(state.metric);
      var v = state.metric === "unemployment"
        ? num(g.unemp_annual) : num(g.weekly_wage);
      return name + ": " + fmtValue(v, meta.format) +
        " (" + meta.basis + (meta.period ? ", " + meta.period : "") +
        ") \u2014 outside Virginia, context only";
    }
    state.ghostLabelFn = ghostLabel;
    state.ghostPaths.forEach(function (p) {
      p.setAttribute("aria-label", ghostLabel(p));
    });
    svg.addEventListener("click", function (e) {
      var slug = e.target.dataset && e.target.dataset.slug;
      if (slug) { select(slug); }
    });
    svg.addEventListener("keydown", function (e) {
      var slug = e.target.dataset && e.target.dataset.slug;
      if (!slug) { return; }
      var idx = sorted.findIndex(function (l) { return l.slug === slug; });
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault(); select(slug, true);
      } else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
        e.preventDefault();
        var next = sorted[(idx + 1) % sorted.length];
        setRoving(next.slug); state.paths[next.slug].focus();
      } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
        e.preventDefault();
        var prev = sorted[(idx - 1 + sorted.length) % sorted.length];
        setRoving(prev.slug); state.paths[prev.slug].focus();
      }
    });
    svg.addEventListener("mousemove", function (e) {
      var wrap = $("map-wrap").getBoundingClientRect();
      var slug = e.target.dataset && e.target.dataset.slug;
      if (slug && state.bySlug[slug]) {
        tooltip.textContent = valueLabel(state.bySlug[slug]);
      } else if (e.target.dataset && e.target.dataset.ghostFips) {
        tooltip.textContent = ghostLabel(e.target);
      } else { tooltip.hidden = true; return; }
      tooltip.style.left =
        Math.min(wrap.width - 180, e.clientX - wrap.left + 14) + "px";
      tooltip.style.top = (e.clientY - wrap.top + 14) + "px";
      tooltip.hidden = false;
    });
    svg.addEventListener("mouseleave", function () {
      tooltip.hidden = true;
    });
    svg.addEventListener("focusin", function (e) {
      var slug = e.target.dataset && e.target.dataset.slug;
      if (slug && state.bySlug[slug]) {
        tooltip.textContent = valueLabel(state.bySlug[slug]);
        tooltip.style.left = "0.5rem"; tooltip.style.top = "0.5rem";
        tooltip.hidden = false;
      }
    });
    svg.addEventListener("focusout", function () {
      tooltip.hidden = true;
    });
    var zoomer = attachZoom(svg, "view", function (slug) { select(slug); },
      function () { renderAreaLabels(); renderOrientation(); });
    $("zoom-in").addEventListener("click", function () { zoomer.zoom(0.7); });
    $("zoom-out").addEventListener("click", function () { zoomer.zoom(1.4); });
    $("zoom-reset").addEventListener("click", zoomer.reset);
  }

  /* ---- Orientation layer (lazy-loaded payload) ----
   * Fetched after first paint so the initial payload stays in
   * budget; interstates default ON once it lands. Failure
   * degrades to no roads/labels, never a broken map. */
  function loadRoads() {
    if (state.roadData || state.roadLoading) { return; }
    state.roadLoading = true;
    fetch("data/road_paths.json?v=" + VERSION)
      .then(function (r) {
        if (!r.ok) { throw new Error("road_paths " + r.status); }
        return r.json();
      })
      .then(function (data) {
        state.roadData = data;
        state.roadLoading = false;
        (data.labels || []).forEach(function (row) {
          state.labelAnchors[row[0]] = [row[1], row[2]];
        });
        var ns = "http://www.w3.org/2000/svg";
        function addRoutes(layerId, rows, cls) {
          var layer = $(layerId);
          if (!layer) { return; }
          ["casing", "line"].forEach(function (part) {
            (rows || []).forEach(function (row) {
              var p = document.createElementNS(ns, "path");
              p.setAttribute("d", row[1]);
              p.setAttribute("class", cls + " road-" + part);
              p.dataset.route = row[0];
              layer.appendChild(p);
            });
          });
        }
        addRoutes("us-road-layer", data.us, "us-route");
        addRoutes("interstate-layer", data.interstate, "interstate-route");
        syncRoadsToggle();
        renderOrientation();
      })
      .catch(function () {
        state.roadLoading = false;
        state.roads = false;
        syncRoadsToggle();
        renderLegend();
      });
  }

  /* ---- Occupation explorer (lazy-loaded payload) ---- */
  function explorerAreas() {
    if (!state.occData) { return []; }
    var fromOcc = state.occData.areas &&
      state.occData.areas[state.explorerSystem];
    if (fromOcc && fromOcc.length) {
      /* MSA list also carries full multi-state metros beside their
         Virginia parts; the map/table partition is the 15 areas
         that tile Virginia, with VA parts labeled. */
      return fromOcc.filter(function (area) {
        return area.partition !== false;
      });
    }
    return (state.data.areas &&
            state.data.areas[state.explorerSystem]) || [];
  }
  function currentOccupation() {
    if (!state.occData) { return null; }
    var list = state.occData.occupations || [];
    for (var i = 0; i < list.length; i += 1) {
      if (String(list[i].code) === String(state.occupation)) {
        return list[i];
      }
    }
    return null;
  }
  function occCell(occ, areaId) {
    return occCellFor(occ, state.explorerSystem, areaId);
  }
  function occCellFor(occ, system, areaId) {
    var dict = occ ? occ[system] : null;
    var cell = dict ? dict[String(areaId)] : null;
    if (!cell || cell.status === "suppressed" ||
        cell.status === "absent") {
      return { status: (cell && cell.status) || "absent" };
    }
    /* Published cells carry status "ok"; normalize it away so
       callers can test cell.status for the not-published state. */
    var published = {};
    Object.keys(cell).forEach(function (key) {
      if (key !== "status") { published[key] = cell[key]; }
    });
    return published;
  }
  function equalGroupBreaks(vals, n) {
    var s = vals.filter(function (v) { return num(v) !== null; })
      .sort(function (x, y) { return x - y; });
    if (s.length < 2) { return []; }
    var breaks = [];
    for (var i = 1; i < n; i += 1) {
      var v = s[Math.floor(i / n * s.length)];
      if (breaks.indexOf(v) === -1) { breaks.push(v); }
    }
    return breaks;
  }
  function buildExplorerMap() {
    var svg = $("explorer-map");
    if (svg.childNodes.length || !state.pathRows.length) { return; }
    var ns = "http://www.w3.org/2000/svg";
    svg.setAttribute("viewBox",
      [0, 0, state.viewBox[0], state.viewBox[1]].join(" "));
    state.pathRows.forEach(function (row) {
      var p = document.createElementNS(ns, "path");
      p.setAttribute("d", row[1]);
      p.setAttribute("class", "locality");
      p.dataset.slug = row[0];
      svg.appendChild(p);
      state.explorerPaths[row[0]] = p;
    });
    var labelLayer = document.createElementNS(ns, "g");
    labelLayer.setAttribute("id", "explorer-area-labels");
    labelLayer.setAttribute("aria-hidden", "true");
    svg.appendChild(labelLayer);
    attachZoom(svg, "explorerView", null);
  }
  function renderExplorer() {
    syncAreaToggles();
    var occ = currentOccupation();
    var status = $("explorer-status");
    if (!state.occData) { return; }
    if (!occ) {
      status.textContent = "Occupation " + state.occupation +
        " is not in the published list \u2014 search above for another.";
      $("explorer-body").hidden = true;
      return;
    }
    status.textContent = "";
    $("explorer-body").hidden = false;
    buildExplorerMap();
    var systemLabel = state.explorerSystem === "msa"
      ? "metro/nonmetro areas"
      : "workforce regions (LWDA = Local Workforce Development Areas)";
    /* Plain data period from the site build, not the explorer
       payload's internal source-file label. */
    var period = (state.data.meta.vintages || {}).oews || "";
    $("explorer-title").textContent = occ.title + " (" + occ.code + ")";
    $("explorer-badge").hidden = !occ.high_demand;
    $("explorer-basis").innerHTML =
      '<strong class="basis-label">Counted where:</strong> region ' +
      "\u00B7 " + esc(systemLabel) +
      (period ? " \u00B7 Source: pay by occupation (OEWS), " +
        esc(String(period)) : "") +
      " \u00B7 " + (state.explorerMeasure === "median"
        ? "typical (median) yearly pay" : "jobs") +
      ". Region figures, not locality figures.";
    var areas = explorerAreas();
    var measure = state.explorerMeasure;
    var vals = areas.map(function (area) {
      var cell = occCell(occ, area.id);
      return cell.status ? null : num(cell[measure]);
    });
    var breaks = equalGroupBreaks(vals, 6);
    var meta = { diverging: false,
                 format: measure === "median" ? "currency" : "count" };
    var nBins = breaks.length + 1;
    /* Paint member locality paths grouped by area. */
    var areaBySlug = {};
    areas.forEach(function (area) {
      var members = area.member_slugs;
      if (!members || !members.length) {
        members = state.data.localities.filter(function (loc) {
          var ref = state.explorerSystem === "msa" ? loc.msa : loc.lwda;
          return ref && String(ref.id) === String(area.id);
        }).map(function (loc) { return loc.slug; });
      }
      members.forEach(function (slug) { areaBySlug[slug] = area; });
    });
    Object.keys(state.explorerPaths).forEach(function (slug) {
      var area = areaBySlug[slug];
      var path = state.explorerPaths[slug];
      if (!area) { path.setAttribute("fill", "var(--nodata)"); return; }
      var cell = occCell(occ, area.id);
      var v = cell.status ? null : num(cell[measure]);
      path.setAttribute("fill",
        rampVar(meta, binIndex(v, breaks), nBins));
      var title = path.querySelector("title");
      if (!title) {
        title = document.createElementNS(
          "http://www.w3.org/2000/svg", "title");
        path.appendChild(title);
      }
      title.textContent = area.name + ": " +
        (v === null ? "not published" : fmtValue(v, meta.format)) +
        " (" + systemLabel + (period ? ", " + period : "") + ")";
    });
    var labelLayer = $("explorer-area-labels");
    if (labelLayer) {
      labelLayer.innerHTML = "";
      var ns = "http://www.w3.org/2000/svg";
      areas.forEach(function (area) {
        var members = area.member_slugs || state.data.localities
          .filter(function (loc) {
            var ref = state.explorerSystem === "msa" ? loc.msa : loc.lwda;
            return ref && String(ref.id) === String(area.id);
          }).map(function (loc) { return loc.slug; });
        var pts = members.map(function (s) {
          return state.bboxes && state.bboxes[s];
        }).filter(Boolean);
        if (!pts.length) { return; }
        var x = 0, y = 0;
        pts.forEach(function (b) {
          x += (b[0] + b[2]) / 2; y += (b[1] + b[3]) / 2;
        });
        var t = document.createElementNS(ns, "text");
        t.setAttribute("x", (x / pts.length).toFixed(1));
        t.setAttribute("y", (y / pts.length).toFixed(1));
        t.setAttribute("class", "area-label");
        t.textContent = shortAreaName(area.name);
        labelLayer.appendChild(t);
      });
    }
    /* Legend: equal-group color ranges + not published. */
    var missing = vals.filter(function (v) { return v === null; }).length;
    var html = "";
    for (var i = 0; i < nBins; i += 1) {
      var label = !breaks.length ? "all published values"
        : i === 0 ? "<" + fmtBreak(breaks[0], meta.format)
        : i === breaks.length ? fmtBreak(breaks[i - 1], meta.format) + "+"
        : fmtBreak(breaks[i - 1], meta.format) + "\u2013" +
          fmtBreak(breaks[i], meta.format);
      html += '<span class="legend-item"><span class="swatch" ' +
        'aria-hidden="true" style="background:' +
        rampVar(meta, i, nBins) + '"></span>' + esc(label) + "</span>";
    }
    html += '<span class="legend-item"><span class="swatch nodata-swatch" ' +
      'aria-hidden="true"></span>not published (' + missing +
      (missing === 1 ? " region)" : " regions)") + "</span>";
    html += '<span class="legend-note">Colors split the ' +
      "published regions into roughly equal groups for this " +
      "occupation.</span>";
    $("explorer-legend").innerHTML = html;
    $("explorer-legend").setAttribute("aria-label",
      "Occupation map legend: " + occ.title + ", " +
      (measure === "median" ? "typical (median) yearly pay"
                            : "jobs") +
      " by " + systemLabel + "; " + missing +
      " regions not published. Colors split the published " +
      "regions into roughly equal groups for this occupation.");

    /* Projections + openings: LWDA scheme only, said out loud. */
    var projPeriod = metricMeta("proj_growth").period;
    var proj = "Projected job change" +
      (projPeriod ? " (" + projPeriod + ")" : "") +
      ": statewide " + fmtValue(occ.proj_state_pct, "pct_signed") + ".";
    if (state.explorerSystem === "lwda" && occ.proj_lwda_pct) {
      var sel = state.bySlug[state.selected];
      var selArea = sel && sel.lwda;
      if (selArea && num(occ.proj_lwda_pct[String(selArea.id)]) !== null) {
        proj += " In " + selArea.name + ": " +
          fmtValue(occ.proj_lwda_pct[String(selArea.id)], "pct_signed") + ".";
      }
      proj += " Per-region change is in the table.";
    } else if (state.explorerSystem === "msa") {
      proj += " Region-level projections are published by " +
        "workforce region (LWDA = Local Workforce Development " +
          "Area), not by metro area \u2014 switch " +
        "the region system to see them.";
    }
    $("explorer-proj").textContent = proj;
    /* The payload note uses internal shorthand; say it plainly.
       Most openings are replacements, stated either way. */
    var openingsNote = occ.openings_note
      ? String(occ.openings_note)
          .replace(/LT 2022-2032/g, "2022-2032 projections")
          .replace(/all 14 LWDAs/g, "all 14 workforce regions")
          .replace(/major-group/g, "broad-group")
          .replace(/openings\/yr/g, "openings a year")
          .replace(/ \(see [^)]*\.csv[^)]*\)/g, "")
      : "Openings: projected openings by detailed occupation and " +
        "region are not published in downloadable form. This site " +
        "shows detailed-occupation job growth and broad-group/" +
        "top-list openings where published, and says which is which.";
    $("explorer-openings").textContent = openingsNote +
      " Most openings replace people who leave an occupation " +
      "(replacements); only some are brand-new jobs.";

    /* Table: state row + all areas, published first. */
    var st = occ.state || {};
    var rows = areas.map(function (area) {
      return { area: area, cell: occCell(occ, area.id) };
    }).sort(function (x, y) {
      var xv = x.cell.status ? -1 : (num(x.cell[measure]) || 0);
      var yv = y.cell.status ? -1 : (num(y.cell[measure]) || 0);
      return yv - xv;
    });
    var table = $("explorer-table");
    table.querySelector("thead").innerHTML =
      "<tr><th>Region (" + esc(systemLabel) + ")</th><th>Jobs</th>" +
      "<th>Typical (median) pay</th><th>Middle half earn (25th" +
      "\u201375th " + termButton("percentile", "percentile") +
      ")</th><th>Share of region jobs</th>" +
      (state.explorerSystem === "lwda"
        ? "<th>Projected change</th>" : "") + "</tr>";
    function cellHtml(cell, area) {
      if (cell.status) {
        return "<td>not published</td><td>not published</td>" +
          "<td>not published</td><td>not published</td>" +
          (state.explorerSystem === "lwda"
            ? "<td>" + projCell(area) + "</td>" : "");
      }
      return "<td>" + fmtInt(cell.emp) + "</td><td>" +
        fmtValue(cell.median, "currency") + "</td><td>" +
        fmtValue(cell.p25, "currency") + " \u2013 " +
        fmtValue(cell.p75, "currency") + "</td><td>" +
        fmtValue(cell.share_pct, "pct") + "</td>" +
        (state.explorerSystem === "lwda"
          ? "<td>" + projCell(area) + "</td>" : "");
    }
    function projCell(area) {
      var v = occ.proj_lwda_pct
        ? num(occ.proj_lwda_pct[String(area.id)]) : null;
      return v === null ? "not published"
                        : fmtValue(v, "pct_signed");
    }
    table.querySelector("tbody").innerHTML =
      "<tr><td><strong>Virginia (statewide)</strong></td><td>" +
      fmtInt(st.emp) + "</td><td>" + fmtValue(st.median, "currency") +
      "</td><td>" + fmtValue(st.p25, "currency") + " \u2013 " +
      fmtValue(st.p75, "currency") + "</td><td>\u2014</td>" +
      (state.explorerSystem === "lwda"
        ? "<td>" + fmtValue(occ.proj_state_pct, "pct_signed") + "</td>"
        : "") + "</tr>" +
      rows.map(function (row) {
        return "<tr><td>" + esc(row.area.name) +
          (row.area.va_part ? " (Virginia part)" : "") + "</td>" +
          cellHtml(row.cell, row.area) + "</tr>";
      }).join("");
    $("explorer-caption").textContent = occ.title + " (" + occ.code +
      ") by " + systemLabel + (period ? ", " + period : "") +
      ". \u201CNot published\u201D means withheld for privacy or " +
      "too few jobs to report \u2014 never zero.";
    var rangeBox = $("explorer-range");
    if (rangeBox) {
      rangeBox.innerHTML = rangeChart(occ, areas, systemLabel, period);
    }
    var input = $("occupation-search");
    var want = occ.title + " (" + occ.code + ")";
    if (document.activeElement !== input) { input.value = want; }
    syncAreaToggles();
  }
  function loadExplorer() {
    if (state.occData) { return Promise.resolve(); }
    if (state.occPromise) { return state.occPromise; }
    state.occLoading = true;
    $("explorer-status").textContent = "Loading occupation data\u2026";
    state.occPromise = fetch("data/oews_occupations.json?v=" + VERSION)
      .then(function (r) {
        if (!r.ok) { throw new Error("oews_occupations.json " + r.status); }
        return r.json();
      })
      .then(function (data) {
        state.occData = data;
        state.occLoading = false;
        var list = $("occupation-list");
        list.innerHTML = (data.occupations || []).map(function (o) {
          return '<option value="' + esc(o.title + " (" + o.code + ")") +
            '"></option>';
        }).join("");
        if (!currentOccupation() && data.occupations &&
            data.occupations.length) {
          var fallback = data.occupations.filter(function (o) {
            return String(o.code) === "15-1252";
          })[0] || data.occupations[0];
          state.explorerNotice =
            "Occupation " + state.occupation + " was not found \u2014 " +
            "showing " + fallback.title + " (" + fallback.code + ").";
          state.occupation = String(fallback.code);
        }
        renderExplorer();
        /* The render grows the page by ~2,000px without a scroll
           event; a pill computed against the pre-render height
           (e.g. bottom-rule Sources on a cold Occupations click
           at a tall viewport) would otherwise stick. */
        refreshScrollspyAfterLayout();
        if (state.explorerNotice) {
          $("explorer-status").textContent = state.explorerNotice;
          state.explorerNotice = null;
        }
        syncUrl();
      })
      .catch(function (err) {
        state.occLoading = false;
        state.occPromise = null;
        $("explorer-status").textContent =
          "Occupation data failed to load (" + err.message + "). " +
          "The map, locality panel, and downloadable CSVs still work; " +
          "reload to retry the explorer.";
        $("explorer-body").hidden = true;
      });
    return state.occPromise;
  }

  /* Scrollspy: the active nav pill is the LAST section whose
     heading has passed ONE reading line -- 18% of viewport
     height, never above the sticky header + 20px -- defaulting
     to Map at the top and to Sources at the page bottom.
     Boundaries are section headings: the #explainers heading
     is the Methodology boundary, the #sources summary is the
     Sources boundary. Deterministic scroll math,
     rAF-throttled; exactly one aria-current at all times.
     Guard: tools/check_scrollspy.py.

     Why one line everywhere (2026-12-12, third geometry-tuned
     CI failure): earlier versions read at header+20px, with
     the trigger dropping to 29%/36%/40% of viewport height
     inside a "tail zone" near the page bottom. Every content
     addition (card header bands, longer Sources list, roads
     caption) shifted the tail geometry and broke the tuned
     constant or the zone edge: in CI at 1920x1080, scrolling
     up 300px from the Methodology landing left 1,426px below
     -- just outside the 1.25-viewportful tail zone -- so the
     trigger collapsed to header+20 (~84px), the explainers
     heading at viewport top 104 had not crossed it, and
     Occupations lit with the Methodology heading on screen;
     up 300px from the bottom, the Sources heading at 287 had
     crossed the 313px tail trigger and Sources stayed lit.
     A single reading line has no zone edge to fall off.
     18% centres the measured CI window at 1920x1080: the
     trigger (194px) must be > 104 (explainers heading after
     up-300 from the Methodology landing; 105 locally) and
     < 287 (Sources heading after up-300 from the bottom;
     336 locally), leaving ~90px clearance on both sides in
     CI geometry. At 2560x1440 the window is 104..672 and
     18% is 259px. The guard asserts >= 15px clearance and
     scrolls headings to trigger +/- 60px, so content growth
     fails with a diagnosis instead of flipping a pill.

     Click intent (the Methodology->Sources slip): at tall
     viewports a nav landing can clamp to max scroll, where
     the bottom rule would force Sources even though the
     reader clicked Methodology -- geometrically identical to
     a manual scroll to the bottom, so only intent can tell
     them apart. A nav click (or hash target) locks the pill
     to the clicked section until the reader actually scrolls
     away from the landing position (>8px). */
  var SPY_SECTIONS = ["map-section", "detail-card", "compare-section",
                      "explorer-section", "explainers", "sources"];
  /* The Methodology nav link targets the #methodology details
     (so the click opens that accordion, parity with Sources),
     while the spy section is the whole #explainers block: the
     pill stays Methodology anywhere in Definitions/methodology,
     open or closed. #explainers deep links still land on the
     section heading and light the same pill. */
  var SPY_NAV = { explainers: "methodology" };
  function spyIndex(id) {
    return SPY_SECTIONS.indexOf(id === "methodology" ? "explainers" : id);
  }
  /* Click intent: {id, y, waiting}. y is the landing scrollY;
     waiting is true while a below-explorer jump waits for the
     lazy occupation data (a reader scroll then cancels it). */
  var spyIntent = null;
  function setActiveNav(id) {
    document.querySelectorAll('.site-nav a[href^="#"]')
      .forEach(function (a) {
        if (a.getAttribute("href") === "#" + (SPY_NAV[id] || id)) {
          a.setAttribute("aria-current", "true");
        } else {
          a.removeAttribute("aria-current");
        }
      });
  }
  function lockScrollspy(id) {
    spyIntent = { id: id, y: window.scrollY, waiting: false };
    setActiveNav(id);
  }
  function landScrollspy(id) {
    if (spyIntent && spyIntent.id === id) {
      spyIntent.y = window.scrollY;
      spyIntent.waiting = false;
    }
    setActiveNav(id);
  }
  /* Layout shifts that are not reader scrolls (explorer render,
     accordion toggle, resize clamp) must not break the lock:
     re-anchor it at the current position, or recompute when
     there is no lock. */
  function refreshScrollspyAfterLayout() {
    if (spyIntent && !spyIntent.waiting) {
      spyIntent.y = window.scrollY;
      setActiveNav(spyIntent.id);
    } else if (!spyIntent) {
      updateScrollspy();
    }
  }
  function updateScrollspy() {
    if (spyIntent) { setActiveNav(spyIntent.id); return; }
    var header = document.querySelector(".site-header");
    /* One reading line everywhere: 18% of viewport height,
       never above the sticky header + 20px (see note above). */
    var trigger = Math.max(
      (header ? header.getBoundingClientRect().bottom : 0) + 20,
      window.innerHeight * 0.18);
    var maxScroll = document.documentElement.scrollHeight -
      window.innerHeight;
    var current = SPY_SECTIONS[0];
    SPY_SECTIONS.forEach(function (id) {
      var el = $(id);
      if (el && el.getBoundingClientRect().top <= trigger) {
        current = id;
      }
    });
    if (maxScroll > 0 && window.scrollY >= maxScroll - 2) {
      current = SPY_SECTIONS[SPY_SECTIONS.length - 1];
    }
    setActiveNav(current);
  }
  function openDetailsFor(el) {
    var d = el && (el.closest("details.explainer") ||
      (el.tagName === "DETAILS" ? el : null));
    if (d) { d.open = true; }
  }
  /* Scroll to a nav section and light its pill. Sections below
     the occupation explorer wait for its lazy load first: jumping
     before it renders lands short, then the explorer's height
     pushes the target ~2,000px further down (the cold-click
     Methodology bug). */
  function goToSection(id) {
    var el = $(id);
    if (!el) { return; }
    lockScrollspy(id);
    openDetailsFor(el);
    var belowExplorer = spyIndex(id) >
      spyIndex("explorer-section");
    if (belowExplorer && !state.occData) {
      spyIntent.waiting = true;
      loadExplorer().then(function () {
        if (!spyIntent || spyIntent.id !== id ||
            location.hash !== "#" + id) { return; }
        openDetailsFor(el);
        el.scrollIntoView();
        landScrollspy(id);
      });
    } else {
      el.scrollIntoView();
      landScrollspy(id);
    }
  }
  function restoreHashTarget() {
    var id = location.hash.slice(1);
    if (!id || !$(id)) { spyIntent = null; updateScrollspy(); return; }
    if (SPY_SECTIONS.indexOf(id) !== -1 || id === "methodology") {
      goToSection(id); return;
    }
    spyIntent = null;
    openDetailsFor($(id));
    $(id).scrollIntoView();
    updateScrollspy();
  }

  function buildMetricOptions() {
    var sel = $("metric-select");
    sel.innerHTML = metricsFor(state.perspective).map(function (id) {
      return '<option value="' + esc(id) + '">' +
        esc(metricMeta(id).label) + "</option>";
    }).join("");
    sel.value = state.metric;
  }
  function setPerspective(perspective) {
    state.perspective = perspective;
    var ids = metricsFor(perspective);
    if (ids.indexOf(state.metric) === -1) { state.metric = ids[0]; }
    buildMetricOptions();
    refresh();
  }

  function buildControls() {
    buildMetricOptions();
    syncRoadsToggle();
    $("roads-toggle").addEventListener("click", function () {
      state.roads = !state.roads;
      if (state.roads) { loadRoads(); }
      syncRoadsToggle();
      renderOrientation();
      renderLegend();
      syncUrl();
    });
    $("metric-select").addEventListener("change", function (e) {
      state.metric = e.target.value; refresh();
    });
    var perspectiveButtons = Array.prototype.slice.call(
      document.querySelectorAll("[data-perspective]"));
    perspectiveButtons.forEach(function (b, index) {
      b.addEventListener("click", function () {
        setPerspective(b.dataset.perspective);
      });
      /* Radiogroup keyboard pattern: arrows/Home/End move and
         select, wrapping at the ends. */
      b.addEventListener("keydown", function (event) {
        var next = null;
        if (event.key === "ArrowRight" || event.key === "ArrowDown") {
          next = perspectiveButtons[
            (index + 1) % perspectiveButtons.length];
        } else if (event.key === "ArrowLeft" ||
                   event.key === "ArrowUp") {
          next = perspectiveButtons[
            (index - 1 + perspectiveButtons.length) %
              perspectiveButtons.length];
        } else if (event.key === "Home") {
          next = perspectiveButtons[0];
        } else if (event.key === "End") {
          next = perspectiveButtons[perspectiveButtons.length - 1];
        }
        if (next) {
          event.preventDefault();
          setPerspective(next.dataset.perspective);
          next.focus();
        }
      });
    });
    document.querySelectorAll("[data-area-system]").forEach(function (b) {
      b.addEventListener("click", function () {
        /* Main map only; the explorer keeps its own system. */
        state.areaSystem = b.dataset.areaSystem;
        refresh();
      });
    });
    document.querySelectorAll("[data-explorer-system]")
      .forEach(function (b) {
        b.addEventListener("click", function () {
          /* Explorer only; the main map keeps its own system. */
          state.explorerSystem = b.dataset.explorerSystem;
          syncAreaToggles();
          loadExplorer(); renderExplorer(); syncUrl();
        });
      });
    document.querySelectorAll("[data-explorer-measure]")
      .forEach(function (b) {
        b.addEventListener("click", function () {
          state.explorerMeasure = b.dataset.explorerMeasure;
          loadExplorer(); renderExplorer();
        });
      });
    var occInput = $("occupation-search");
    function pickOccupation() {
      var raw = occInput.value.trim();
      var match = raw.match(/\((\d{2}-\d{4})\)\s*$/) ||
                  raw.match(/^(\d{2}-\d{4})$/);
      var code = match ? match[1] : null;
      if (!code && state.occData) {
        var found = (state.occData.occupations || []).filter(function (o) {
          return o.title.toLowerCase() === raw.toLowerCase();
        })[0];
        if (found) { code = String(found.code); }
      }
      if (code) {
        if (code !== state.occupation) {
          state.occupation = code;
          loadExplorer(); renderExplorer(); syncUrl();
        }
        return;
      }
      /* No exact pick: say so when nothing even partially matches,
         instead of leaving the previous occupation looking chosen.
         Partial matches stay quiet (the datalist is still open). */
      var status = $("explorer-status");
      if (!raw) {
        if (status.dataset.noMatch) {
          status.textContent = ""; delete status.dataset.noMatch;
        }
        return;
      }
      if (!state.occData) { loadExplorer(); return; }
      var q = raw.toLowerCase();
      var partial = (state.occData.occupations || []).some(function (o) {
        return o.title.toLowerCase().indexOf(q) !== -1 ||
          String(o.code).indexOf(q) !== -1;
      });
      if (!partial) {
        status.textContent = "No occupation matches \u201C" + raw +
          "\u201D \u2014 pick one from the list or search by " +
          "occupation " +
          "code (for example 15-1252).";
        status.dataset.noMatch = "1";
      } else if (status.dataset.noMatch) {
        status.textContent = ""; delete status.dataset.noMatch;
      }
    }
    occInput.addEventListener("change", pickOccupation);
    occInput.addEventListener("input", pickOccupation);
    occInput.addEventListener("focus", loadExplorer);
    /* Lazy-load on scroll into view. */
    if ("IntersectionObserver" in window) {
      var io = new IntersectionObserver(function (entries) {
        if (entries.some(function (e) { return e.isIntersecting; })) {
          loadExplorer(); io.disconnect();
        }
      }, { rootMargin: "200px" });
      io.observe($("explorer-section"));
    }

    var sorted = state.data.localities.slice().sort(function (x, y) {
      return x.name.localeCompare(y.name);
    });
    ["compare-a", "compare-b"].forEach(function (id) {
      var sel = $(id);
      var none = document.createElement("option");
      none.value = ""; none.textContent = "\u2014 none \u2014";
      sel.appendChild(none);
      sorted.forEach(function (loc) {
        var o = document.createElement("option");
        o.value = loc.slug; o.textContent = loc.name;
        sel.appendChild(o);
      });
    });
    $("compare-a").value = state.compareA || "";
    $("compare-b").value = state.compareB || "";
    $("compare-a").addEventListener("change", function (e) {
      state.compareA = e.target.value || null; refresh();
    });
    $("compare-b").addEventListener("change", function (e) {
      state.compareB = e.target.value || null; refresh();
    });
    $("compare-add").addEventListener("click", function () {
      if (!state.selected) { return; }
      state.compareA = state.selected;
      $("compare-a").value = state.compareA;
      refresh();
      var reduced = window.matchMedia(
        "(prefers-reduced-motion: reduce)").matches;
      $("compare-section").scrollIntoView(
        { behavior: reduced ? "auto" : "smooth" });
      $("compare-heading").focus({ preventScroll: true });
    });

    var index = $("locality-index");
    sorted.forEach(function (loc) {
      var b = document.createElement("button");
      b.type = "button"; b.textContent = loc.name; b.dataset.slug = loc.slug;
      b.addEventListener("click", function () { select(loc.slug, true); });
      index.appendChild(b);
    });

    /* Search combobox (sibling pattern). */
    var input = $("locality-search"), list = $("search-listbox");
    var active = -1, matches = [];
    function closeList() {
      list.hidden = true; input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
      active = -1;
    }
    function openList() {
      var q = input.value.trim().toLowerCase();
      matches = sorted.filter(function (loc) {
        return loc.name.toLowerCase().indexOf(q) !== -1;
      }).slice(0, 12);
      if (matches.length) {
        list.innerHTML = matches.map(function (loc, i) {
          return '<li role="option" id="search-opt-' + i +
            '" data-slug="' + loc.slug + '" aria-selected="' +
            (i === active) + '">' + esc(loc.name) + "</li>";
        }).join("");
      } else {
        list.innerHTML = '<li role="option" class="search-empty" ' +
          'aria-selected="false" aria-disabled="true">No localities ' +
          "match \u201C" + esc(input.value.trim()) + "\u201D</li>";
      }
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      if (active >= 0 && matches[active]) {
        input.setAttribute("aria-activedescendant", "search-opt-" + active);
      } else {
        input.removeAttribute("aria-activedescendant");
      }
    }
    input.addEventListener("input", function () {
      active = -1; openList(); syncClearButton();
    });
    $("locality-clear").addEventListener("click", function () {
      closeList(); select(null); input.focus();
    });
    input.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (list.hidden) { openList(); return; }
        if (!matches.length) { return; }
        active = e.key === "ArrowDown"
          ? Math.min(matches.length - 1, active + 1)
          : Math.max(0, active - 1);
        openList();
      } else if (e.key === "Enter" && matches.length) {
        if (active < 0) { active = 0; }
        e.preventDefault();
        select(matches[active].slug, true);
        input.value = matches[active].name;
        closeList();
      } else if (e.key === "Escape") {
        if (!list.hidden) { closeList(); }
        else if (state.selected || input.value) { select(null); }
      }
    });
    list.addEventListener("click", function (e) {
      var slug = e.target.dataset && e.target.dataset.slug;
      if (slug) {
        select(slug);
        input.value = state.bySlug[slug].name;
        closeList();
      }
    });
    document.addEventListener("click", function (e) {
      if (!e.target.closest(".combobox")) { closeList(); }
    });

    $("expand-all").addEventListener("click", function () {
      document.querySelectorAll("details.explainer").forEach(function (d) {
        d.open = true;
      });
      refreshScrollspyAfterLayout();
    });
    $("collapse-all").addEventListener("click", function () {
      document.querySelectorAll("details.explainer").forEach(function (d) {
        d.open = false;
      });
      refreshScrollspyAfterLayout();
    });
    document.querySelectorAll("details.explainer").forEach(function (d) {
      d.addEventListener("toggle", refreshScrollspyAfterLayout);
    });
    var printState = null;
    window.addEventListener("beforeprint", function () {
      printState = [];
      document.querySelectorAll("details.explainer").forEach(function (d) {
        printState.push(d.open); d.open = true;
      });
    });
    window.addEventListener("afterprint", function () {
      if (!printState) { return; }
      document.querySelectorAll("details.explainer")
        .forEach(function (d, i) { d.open = printState[i]; });
      printState = null;
    });
    window.addEventListener("hashchange", restoreHashTarget);
    document.querySelectorAll('.site-nav a[href^="#"]')
      .forEach(function (a) {
        a.addEventListener("click", function (e) {
          var id = a.getAttribute("href").slice(1);
          /* Take over the jump (pushState sets the hash without
             the browser's anchor jump): goToSection locks the
             pill to the clicked section, waits for the explorer
             render when the target is below it, and records the
             landing position. A repeated click on the current
             hash lands the same way, so it cannot slip either. */
          e.preventDefault();
          if (location.hash !== "#" + id) {
            history.pushState(null, "", "#" + id);
          }
          goToSection(id);
        });
      });
    var spyTicking = false;
    function queueScrollspy() {
      if (spyTicking) { return; }
      spyTicking = true;
      window.requestAnimationFrame(function () {
        spyTicking = false;
        if (spyIntent) {
          if (Math.abs(window.scrollY - spyIntent.y) <= 8) {
            setActiveNav(spyIntent.id);
            return;
          }
          /* The reader scrolled away from the landing (or, while
             a below-explorer jump was waiting, took over):
             release the lock and let scroll math decide. */
          spyIntent = null;
        }
        updateScrollspy();
      });
    }
    window.addEventListener("scroll", queueScrollspy,
                            { passive: true });
    window.addEventListener("resize", function () {
      refreshScrollspyAfterLayout();
      queueScrollspy();
      renderAreaLabels();
      renderOrientation();
    });
    /* A reader gesture while a below-explorer jump is waiting
       cancels the pending jump instead of yanking the page
       back after the data arrives. Gestures after landing are
       handled by the movement check in queueScrollspy, so a
       wheel tick at the clamped bottom changes nothing. */
    function cancelWaitingJump() {
      if (spyIntent && spyIntent.waiting) { spyIntent = null; }
    }
    window.addEventListener("wheel", cancelWaitingJump,
                            { passive: true });
    window.addEventListener("touchmove", cancelWaitingJump,
                            { passive: true });
    window.addEventListener("keydown", function (e) {
      var t = e.target;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" ||
                t.tagName === "SELECT" || t.isContentEditable)) {
        return;
      }
      if (["PageDown", "PageUp", "Home", "End", "ArrowDown",
           "ArrowUp", " "].indexOf(e.key) !== -1) {
        cancelWaitingJump();
      }
    });
    updateScrollspy();
  }

  function fetchJson(url, required) {
    return fetch(url).then(function (r) {
      if (!r.ok) { throw new Error(url.split("?")[0] + " " + r.status); }
      return r.json();
    }).catch(function (err) {
      if (required) { throw err; }
      return null; /* optional layer: degrade, never blank */
    });
  }

  function init() {
    setupGlossary();
    var params = new URLSearchParams(location.search);
    Promise.all([
      fetchJson("data/site_data.json?v=" + VERSION, true),
      fetchJson("data/map_paths.json?v=" + VERSION, true),
      fetchJson("data/ghost_paths.json?v=" + VERSION, false)
    ]).then(function (results) {
      state.data = results[0];
      (state.data.localities || []).forEach(function (loc) {
        state.bySlug[loc.slug] = loc;
      });
      /* Bad deep-link values fall back to defaults, never silently. */
      var notices = [];
      var perspective = params.get("perspective");
      if (PERSPECTIVES[perspective]) {
        state.perspective = perspective;
      } else if (params.has("perspective")) {
        notices.push("We couldn\u2019t find a perspective called \u201C" +
          perspective + "\u201D \u2014 showing jobs located here instead.");
      }
      var metric = params.get("metric");
      if (metric && (FALLBACK[metric] ||
          (state.data.metrics && state.data.metrics[metric]))) {
        state.metric = metric;
        state.perspective = metricMeta(metric).perspective;
      } else if (params.has("metric")) {
        notices.push("We couldn\u2019t find a map layer called \u201C" +
          metric + "\u201D \u2014 showing the default layer for this " +
          "perspective instead.");
        state.metric = metricsFor(state.perspective)[0];
      } else {
        var ids = metricsFor(state.perspective);
        if (ids.indexOf(state.metric) === -1) { state.metric = ids[0]; }
      }
      var areaSystem = params.get("area-system");
      if (areaSystem === "lwda" || areaSystem === "msa") {
        state.areaSystem = areaSystem;
        /* Legacy links carried only area-system, when it drove
           both controls; new links always pair it with an
           explicit explorer-system, so absence means legacy. */
        if (!params.has("explorer-system")) {
          state.explorerSystem = areaSystem;
        }
      } else if (params.has("area-system")) {
        notices.push("We couldn\u2019t find a region system called \u201C" +
          areaSystem + "\u201D \u2014 showing workforce regions " +
          "(LWDA = Local Workforce Development Areas) " +
          "instead.");
      }
      var explorerSystem = params.get("explorer-system");
      if (explorerSystem === "lwda" || explorerSystem === "msa") {
        state.explorerSystem = explorerSystem;
      } else if (params.has("explorer-system")) {
        notices.push("We couldn\u2019t find an explorer region system " +
          "called \u201C" + explorerSystem + "\u201D \u2014 showing " +
          "workforce regions (LWDA) in the explorer instead.");
      }
      var occupation = params.get("occupation");
      if (occupation) {
        if (/^\d{2}-\d{4}$/.test(occupation)) {
          state.occupation = occupation;
        } else {
          notices.push("We couldn\u2019t find an occupation code " +
            "called \u201C" + occupation + "\u201D \u2014 showing " +
            "Software Developers (15-1252) instead.");
        }
      }
      var roads = params.get("roads");
      if (roads === "0") {
        state.roads = false;
      } else if (roads !== null && roads !== "1") {
        notices.push("We couldn\u2019t use the roads setting \u201C" +
          roads + "\u201D \u2014 showing interstates instead.");
      }
      var loc = params.get("locality");
      state.selected = state.bySlug[loc] ? loc : null;
      if (params.has("locality") && !state.bySlug[loc]) {
        notices.push("We couldn\u2019t find a locality called \u201C" +
          loc + "\u201D \u2014 showing the statewide summary; search " +
          "above or pick from the map.");
      }
      /* Defaults apply only when compare is absent entirely. An
         explicit "none" (or empty) side is honored, including
         one-side-none and both-none. */
      if (!params.has("compare")) {
        state.compareA = "spotsylvania-county";
        state.compareB = "arlington-county";
      } else {
        var cmp = (params.get("compare") || "").split(",");
        var defaults = ["spotsylvania-county", "arlington-county"];
        var badCmp = cmp.length !== 2;
        state.compareA = null; state.compareB = null;
        [0, 1].forEach(function (i) {
          var part = (cmp[i] || "").trim();
          if (part === "" || part === "none") {
            /* explicit none: leave null */
          } else if (state.bySlug[part]) {
            if (i === 0) { state.compareA = part; }
            else { state.compareB = part; }
          } else {
            badCmp = true;
            if (i === 0) { state.compareA = defaults[0]; }
            else { state.compareB = defaults[1]; }
          }
        });
        if (state.compareA && state.compareA === state.compareB) {
          badCmp = true;
          state.compareB = state.compareA === defaults[1]
            ? defaults[0] : defaults[1];
        }
        if (badCmp) {
          function cmpName(slug) {
            return slug && state.bySlug[slug]
              ? state.bySlug[slug].name : "none";
          }
          notices.push("We couldn\u2019t use the comparison \u201C" +
            params.get("compare") + "\u201D \u2014 comparing " +
            cmpName(state.compareA) + " and " +
            cmpName(state.compareB) + " instead.");
        }
      }
      /* Default slugs must exist even on a partial data build. */
      ["compareA", "compareB"].forEach(function (key) {
        if (state[key] && !state.bySlug[state[key]]) {
          var fallback = state.data.localities.filter(function (l) {
            return l.slug !== state.compareA &&
              l.slug !== state.compareB;
          })[0] || state.data.localities[0];
          state[key] = fallback ? fallback.slug : null;
        }
      });
      buildMap(results[1], results[2]);
      buildControls();
      renderExplainers();
      refresh();
      if (state.selected) {
        $("locality-search").value = state.bySlug[state.selected].name;
      }
      syncClearButton();
      if (notices.length) {
        var notice = $("deep-link-notice");
        notice.textContent = notices.join(" ");
        notice.hidden = false;
      }
      /* A deep link naming an occupation is an explicit request:
         load the explorer now instead of waiting for scroll. */
      if (params.has("occupation")) { loadExplorer(); }
      /* Orientation geometry lazy-loads after first paint
         (labels need it even when interstates are toggled off). */
      if ("requestIdleCallback" in window) {
        requestIdleCallback(loadRoads, { timeout: 1500 });
      } else {
        setTimeout(loadRoads, 0);
      }
      /* The browser's anchor jump happened before the data
         rendered (and before the explorer lazy-loads), so it
         lands short on deep links below the fold; re-land on
         the hash target now that heights are final, and set
         the nav pill from the real position. */
      restoreHashTarget();
    }).catch(function (err) {
      $("detail-placeholder-heading").textContent =
        "Data failed to load";
      $("detail-placeholder-sub").textContent =
        err.message + ". The downloadable CSVs below still work.";
      $("detail-placeholder").innerHTML = "";
      $("freshness-line").textContent =
        "Data failed to load (" + err.message + ").";
      $("explorer-status").textContent =
        "Occupation explorer unavailable until site data loads.";
    });
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { fmtValue: fmtValue, binIndex: binIndex,
                       FALLBACK: FALLBACK, GLOSSARY: GLOSSARY,
                       GLOSSARY_ORDER: GLOSSARY_ORDER,
                       termButton: termButton,
                       distributionModel: distributionModel,
                       metricDistribution: metricDistribution,
                       commuteSegments: commuteSegments,
                       ownershipSegments: ownershipSegments,
                       destinationRows: destinationRows,
                       industryRows: industryRows,
                       dumbbellModel: dumbbellModel,
                       rangeModel: rangeModel,
                       sectorModel: sectorModel,
                       openingsModel: openingsModel,
                       beaModel: beaModel,
                       compareModel: compareModel,
                       wageTierModel: wageTierModel,
                       growthModel: growthModel,
                       labelTier: labelTier,
                       selectLabels: selectLabels,
                       shortLocalityName: shortLocalityName };
  }
  if (typeof document !== "undefined") {
    document.addEventListener("DOMContentLoaded", init);
  }
})();
