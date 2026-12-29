/**
 * Safe deterministic local calculator and unit converter for Friday Desktop.
 *
 * Extracted from `capabilityRouter.ts` as a pure, zero-dependency module so
 * arithmetic and unit-conversion logic can be tested and evolved independently.
 */

const UNIT_FACTORS: Record<string, [string, number, string]> = {
  mm: ["length", 0.001, "mm"],
  cm: ["length", 0.01, "cm"],
  m: ["length", 1, "m"],
  meter: ["length", 1, "m"],
  meters: ["length", 1, "m"],
  km: ["length", 1000, "km"],
  kilometer: ["length", 1000, "km"],
  kilometers: ["length", 1000, "km"],
  in: ["length", 0.0254, "in"],
  inch: ["length", 0.0254, "in"],
  inches: ["length", 0.0254, "in"],
  ft: ["length", 0.3048, "ft"],
  foot: ["length", 0.3048, "ft"],
  feet: ["length", 0.3048, "ft"],
  mi: ["length", 1609.344, "miles"],
  mile: ["length", 1609.344, "miles"],
  miles: ["length", 1609.344, "miles"],
  g: ["mass", 1, "g"],
  gram: ["mass", 1, "g"],
  grams: ["mass", 1, "g"],
  kg: ["mass", 1000, "kg"],
  kilogram: ["mass", 1000, "kg"],
  kilograms: ["mass", 1000, "kg"],
  oz: ["mass", 28.349523125, "oz"],
  lb: ["mass", 453.59237, "lbs"],
  lbs: ["mass", 453.59237, "lbs"],
  pound: ["mass", 453.59237, "lbs"],
  pounds: ["mass", 453.59237, "lbs"],
  kb: ["data", 1024, "KB"],
  mb: ["data", 1024 ** 2, "MB"],
  gb: ["data", 1024 ** 3, "GB"],
  tb: ["data", 1024 ** 4, "TB"],
  sec: ["time", 1, "seconds"],
  seconds: ["time", 1, "seconds"],
  min: ["time", 60, "minutes"],
  minutes: ["time", 60, "minutes"],
  hr: ["time", 3600, "hours"],
  hour: ["time", 3600, "hours"],
  hours: ["time", 3600, "hours"],
};

function fmtCalcNum(n: number): string {
  if (!Number.isFinite(n)) return String(n);
  if (Math.abs(n - Math.round(n)) < 1e-9) return Math.round(n).toLocaleString("en-US");
  const r = Math.round(n * 100) / 100;
  return r.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

function evalSafeArithmetic(expr: string): number | null {
  const tokens = expr.match(/\d+(?:\.\d+)?|[+\-*/()]/g);
  if (!tokens || tokens.join("") !== expr.replace(/\s+/g, "")) return null;
  let pos = 0;
  const parseExpr = (): number => {
    let val = parseTerm();
    while (pos < tokens.length && (tokens[pos] === "+" || tokens[pos] === "-")) {
      const op = tokens[pos++];
      const rhs = parseTerm();
      val = op === "+" ? val + rhs : val - rhs;
    }
    return val;
  };
  const parseTerm = (): number => {
    let val = parseFactor();
    while (pos < tokens.length && (tokens[pos] === "*" || tokens[pos] === "/")) {
      const op = tokens[pos++];
      const rhs = parseFactor();
      if (op === "/" && rhs === 0) return Number.NaN;
      val = op === "*" ? val * rhs : val / rhs;
    }
    return val;
  };
  const parseFactor = (): number => {
    const tok = tokens[pos];
    if (tok === "-") {
      pos++;
      return -parseFactor();
    }
    if (tok === "+") {
      pos++;
      return parseFactor();
    }
    if (tok === "(") {
      pos++;
      const v = parseExpr();
      if (tokens[pos] !== ")") return Number.NaN;
      pos++;
      return v;
    }
    pos++;
    return Number(tok);
  };
  const out = parseExpr();
  return pos === tokens.length && Number.isFinite(out) ? out : null;
}

export function evaluateQuickCalcLocal(
  rawText: string,
): { expression: string; result: string } | null {
  const clean = (rawText || "").trim().replace(/\s+/g, " ");
  if (!clean || clean.length > 120) return null;

  const pct = clean.match(
    /^(?:(?:what(?:'s|\s+is)|how\s+much\s+is|calculate|compute)\s+)?(-?\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*[?!.]*$/i,
  );
  if (pct) {
    const p = Number(pct[1]);
    const b = Number(pct[2].replace(/,/g, ""));
    if (Number.isFinite(p) && Number.isFinite(b)) {
      const expression = `${fmtCalcNum(p)}% of ${fmtCalcNum(b)}`;
      return { expression, result: `${expression} is ${fmtCalcNum((p / 100) * b)}.` };
    }
  }

  const conv = clean.match(
    /^(?:(?:please\s+)?(?:convert|what(?:'s|\s+is))\s+)?(-?\d+(?:,\d{3})*(?:\.\d+)?)\s*(°?[a-zA-Z]+)\s+(?:to|in|into)\s+(°?[a-zA-Z]+)\s*[?!.]*$/i,
  );
  if (conv) {
    const val = Number(conv[1].replace(/,/g, ""));
    const sRaw = conv[2].toLowerCase().replace(/^°/, "");
    const dRaw = conv[3].toLowerCase().replace(/^°/, "");
    const tempNorm = (u: string) =>
      u === "c" || u === "celsius"
        ? "C"
        : u === "f" || u === "fahrenheit"
          ? "F"
          : u === "k" || u === "kelvin"
            ? "K"
            : null;
    const ts = tempNorm(sRaw);
    const td = tempNorm(dRaw);
    if (ts && td && Number.isFinite(val)) {
      const cVal = ts === "C" ? val : ts === "F" ? ((val - 32) * 5) / 9 : val - 273.15;
      const out = td === "C" ? cVal : td === "F" ? (cVal * 9) / 5 + 32 : cVal + 273.15;
      return {
        expression: `${fmtCalcNum(val)}°${ts} to °${td}`,
        result: `${fmtCalcNum(val)}°${ts} is ${fmtCalcNum(out)}°${td}.`,
      };
    }
    const sf = UNIT_FACTORS[sRaw];
    const df = UNIT_FACTORS[dRaw];
    if (sf && df && sf[0] === df[0] && Number.isFinite(val)) {
      const out = (val * sf[1]) / df[1];
      return {
        expression: `${fmtCalcNum(val)} ${sf[2]} to ${df[2]}`,
        result: `${fmtCalcNum(val)} ${sf[2]} is ${fmtCalcNum(out)} ${df[2]}.`,
      };
    }
  }

  const mathM = clean.match(
    /^(?:(?:what(?:'s|\s+is)|how\s+much\s+is|calculate|compute|solve)\s+)?([0-9.,\s+\-*/()xX×÷]+|(?:\d+(?:\.\d+)?\s+(?:plus|minus|times|multiplied\s+by|divided\s+by)\s+\d+(?:\.\d+)?(?:\s+(?:plus|minus|times|divided\s+by)\s+\d+(?:\.\d+)?)*))\s*[?!.]*$/i,
  );
  if (mathM) {
    const rawExpr = mathM[1].trim();
    if (/[+\-*/xX×÷]|\b(?:plus|minus|times|multiplied\s+by|divided\s+by)\b/i.test(rawExpr)) {
      const norm = rawExpr
        .replace(/,/g, "")
        .replace(/\bmultiplied\s+by\b|\btimes\b|[xX×]/gi, "*")
        .replace(/\bdivided\s+by\b|÷/gi, "/")
        .replace(/\bplus\b/gi, "+")
        .replace(/\bminus\b/gi, "-");
      const val = evalSafeArithmetic(norm);
      if (val !== null) {
        return { expression: rawExpr, result: `${rawExpr} is ${fmtCalcNum(val)}.` };
      }
    }
  }
  return null;
}
