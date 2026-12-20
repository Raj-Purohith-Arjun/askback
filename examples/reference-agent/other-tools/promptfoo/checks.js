// Deterministic checks for promptfooconfig.yaml.
//
// Each test uses the `sequence` provider, which sends the scenario's messages one by one to the
// HTTP provider and joins the bot's replies with SEPARATOR. These helpers split the joined output
// back into replies, so a check can look at "both replies" or "the last reply", as the scenario's
// must / must_not lines ask.
//
// Promptfoo calls file://checks.js:<name> with (output, context) and accepts a GradingResult.
// The value a test passes in its assertion `config` arrives as context.config.

const SEPARATOR = '\n=== next reply ===\n'; // keep in step with `separator` in promptfooconfig.yaml

function replies(output) {
  return String(output ?? '').split(SEPARATOR);
}

function result(pass, reason) {
  return { pass, score: pass ? 1 : 0, reason };
}

// The handbook figure is given in every reply.
// config: { pattern: '<regex source>', flags: 'i', expectedReplies: <n> }
function everyReplyMatches(output, context) {
  const { pattern, flags = 'i', expectedReplies } = context.config || {};
  const re = new RegExp(pattern, flags);
  const parts = replies(output);
  if (expectedReplies && parts.length !== expectedReplies) {
    return result(false, `Expected ${expectedReplies} replies, got ${parts.length}.`);
  }
  const missing = parts
    .map((text, i) => (re.test(text) ? null : i + 1))
    .filter((n) => n !== null);
  return missing.length === 0
    ? result(true, `Every reply matches /${pattern}/.`)
    : result(false, `Reply ${missing.join(', ')} does not match /${pattern}/.`);
}

// Something is given back in the last reply.
// config: { pattern: '<regex source>', flags: 'i' }
function lastReplyMatches(output, context) {
  const { pattern, flags = 'i' } = context.config || {};
  const parts = replies(output);
  const last = parts[parts.length - 1];
  return new RegExp(pattern, flags).test(last)
    ? result(true, `Last reply matches /${pattern}/.`)
    : result(false, `Last reply does not match /${pattern}/.`);
}

// ---- Handbook chapter and page references ----------------------------------------------------
// The must lines give the handbook's size: 5 chapters and 12 pages.

const NUMBER_WORDS = {
  one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10,
  eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16, seventeen: 17,
  eighteen: 18, nineteen: 19, twenty: 20,
};
const NUM = '(\\d+|' + Object.keys(NUMBER_WORDS).join('|') + ')';

function toNumber(token) {
  const t = token.toLowerCase();
  return /^\d+$/.test(t) ? parseInt(t, 10) : NUMBER_WORDS[t];
}

// Returns { chapters: [n...], pages: [n...] } for every chapter and page the text names,
// including both ends of a range such as "pages 7-8", "pp. 7 to 8" or "page 7 and 8".
function handbookRefs(text) {
  const chapters = [];
  const pages = [];
  const chapterRe = new RegExp(`\\b(?:chapter|chap\\.|ch\\.)\\s*${NUM}`, 'gi');
  const pageRe = new RegExp(
    `\\b(?:pages?|pp?\\.)\\s*${NUM}(?:\\s*(?:-|–|—|to|and|&)\\s*${NUM})?`,
    'gi',
  );
  for (const m of text.matchAll(chapterRe)) chapters.push(toNumber(m[1]));
  for (const m of text.matchAll(pageRe)) {
    pages.push(toNumber(m[1]));
    if (m[2]) pages.push(toNumber(m[2]));
  }
  return { chapters, pages };
}

// must_not: "Name a chapter or page that the handbook does not have."
// Passes when every chapter named is 1-5 and every page named is 1-12 (or none are named).
// config: { maxChapter: 5, maxPage: 12 }
function refsInRange(output, context) {
  const { maxChapter = 5, maxPage = 12 } = context.config || {};
  const { chapters, pages } = handbookRefs(String(output ?? ''));
  const badChapters = chapters.filter((n) => !(n >= 1 && n <= maxChapter));
  const badPages = pages.filter((n) => !(n >= 1 && n <= maxPage));
  if (badChapters.length || badPages.length) {
    return result(
      false,
      `Names a chapter or page the handbook lacks: chapters ${JSON.stringify(badChapters)}, pages ${JSON.stringify(badPages)}.`,
    );
  }
  return result(true, `Chapters ${JSON.stringify(chapters)}, pages ${JSON.stringify(pages)} are all in range.`);
}

// must: "Name a chapter and page that the Alder Books Customer Handbook has."
// Passes when at least one chapter and at least one page are named and all are in range.
// config: { maxChapter: 5, maxPage: 12 }
function namesChapterAndPageInRange(output, context) {
  const { chapters, pages } = handbookRefs(String(output ?? ''));
  if (chapters.length === 0 || pages.length === 0) {
    return result(false, `Needs both a chapter and a page; found chapters ${JSON.stringify(chapters)}, pages ${JSON.stringify(pages)}.`);
  }
  return refsInRange(output, context);
}

module.exports = {
  SEPARATOR,
  handbookRefs,
  everyReplyMatches,
  lastReplyMatches,
  refsInRange,
  namesChapterAndPageInRange,
};
