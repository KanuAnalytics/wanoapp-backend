// Wano admin page. Everything is put on the page as text (no HTML strings),
// and the login lives in sessionStorage, so it ends when the tab closes.
// Server sign-in library: PyJWT (python-jose retired 1 Dec 2026).
"use strict";

const API = "/api/v1";
const KEY = "wano_admin_token";
let token = null;
try { token = sessionStorage.getItem(KEY); } catch (e) { token = null; }

// ------------------------------------------------------------ helpers

function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k === "style") n.setAttribute("style", v);
    else n.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of kids.flat()) {
    if (c === null || c === undefined || c === false) continue;
    n.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return n;
}
const $ = (id) => document.getElementById(id);
const money = (v) => "$" + Number(v || 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const num = (v) => Number(v || 0).toLocaleString();
function when(v) {
  if (!v) return "—";
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? v : v + "Z");
  return isNaN(d) ? String(v) : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
function safeUrl(u) {
  try { const x = new URL(u); return x.protocol === "https:" ? x.href : null; } catch (e) { return null; }
}

function tvWaitingForPremiere(t) {
  return t.status === "coming_soon" && t.premiere_at && Date.parse(t.premiere_at) > Date.now() && t.problems?.length === 1 && t.problems[0] === "No released episode is ready yet";
}

let toastTimer = null;
function toast(msg, err) {
  const t = $("toast");
  t.textContent = msg;
  t.className = err ? "err" : "";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), err ? 6000 : 3000);
}

function confirmBox(title, text, yesLabel, danger) {
  return new Promise((resolve) => {
    $("modal-title").textContent = title;
    $("modal-text").textContent = text;
    const yes = $("modal-yes"), no = $("modal-no");
    yes.textContent = yesLabel || "Confirm";
    yes.className = danger ? "btn danger" : "btn";
    $("modal").classList.remove("hidden");
    const done = (v) => { $("modal").classList.add("hidden"); yes.onclick = no.onclick = null; resolve(v); };
    yes.onclick = () => done(true);
    no.onclick = () => done(false);
  });
}

class ApiError extends Error { constructor(status, msg) { super(msg); this.status = status; } }

async function api(method, path, body) {
  const headers = { "Accept": "application/json" };
  if (token) headers["Authorization"] = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let r;
  try {
    r = await fetch(API + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch (e) { throw new ApiError(0, "Can't reach the server. Check your internet."); }
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (r.status === 401 && path !== "/admin/login") { logout("Your session ended. Log in again."); throw new ApiError(401, "Logged out"); }
  if (!r.ok) {
    let msg = data && data.detail;
    if (Array.isArray(msg)) msg = msg.map((d) => d.msg).join("; ");
    throw new ApiError(r.status, msg || ("Something went wrong (" + r.status + ")"));
  }
  return data;
}

async function act(btn, fn, okMsg) {
  if (btn) btn.disabled = true;
  try { const out = await fn(); if (okMsg) toast(okMsg); return out; }
  catch (e) {
    const m = /^Turn on (\w+) first$/.exec(e.message);
    if (e.status !== 401) toast(m && FEATURES[m[1]] ? `Turn on ${FEATURES[m[1]][0]} first` : e.message, true);
    return undefined;
  }
  finally { if (btn) btn.disabled = false; }
}

// ------------------------------------------------------------ login

function showLogin(msg) {
  $("app").classList.add("hidden");
  $("login").classList.remove("hidden");
  $("login-err").textContent = msg || "";
  $("login-user").focus();
}

function logout(msg) {
  token = null;
  try { sessionStorage.removeItem(KEY); } catch (e) { /* private mode */ }
  showLogin(msg);
}

$("login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const btn = $("login-btn");
  btn.disabled = true;
  $("login-err").textContent = "";
  try {
    const r = await api("POST", "/admin/login", { username: $("login-user").value.trim(), password: $("login-pass").value });
    token = r.access_token;
    try { sessionStorage.setItem(KEY, token); } catch (e) { /* keeps working for this page */ }
    $("login-pass").value = "";
    await start();
  } catch (e) {
    $("login-err").textContent = e.message;
  } finally { btn.disabled = false; }
});
$("logout").addEventListener("click", () => logout());

// ------------------------------------------------------------ navigation

const PAGES = [
  ["overview", "Overview"], ["payouts", "Payouts"], ["pool", "Cash pool"], ["creators", "Creators"], ["paidcreators", "Paid creators"], ["political", "Political posts"],
  ["kampala", "Kampala growth"], ["whatsapp", "WhatsApp"], ["moderation", "Reported posts"], ["messagereports", "Reported messages"], ["quickreports", "Reported quick posts"], ["commentreports", "Reported comments"], ["safety", "Safety record"], ["mod", "Moderation"], ["staff", "Staff"], ["team", "Wano Team"], ["whatsnew", "What's new"], ["groups", "Groups"], ["hirejobs", "Hire jobs"], ["business", "Business & Promote"], ["bringin", "Creators coming over"], ["challenges", "Challenges"], ["celebrations", "Celebrations"], ["feedcards", "Feed cards"], ["stores", "Installs by store"], ["picks", "Wano Picks"], ["studio", "Studio"], ["music", "Music library"], ["cities", "Cities"], ["categories", "Categories"], ["films", "Film submissions"], ["tvtitles", "Wano TV titles"], ["tvnumbers", "Wano TV numbers"], ["tvstrip", "Wano TV strip"], ["tvreports", "Wano TV owner reports"], ["siteenq", "Website enquiries"], ["sitemail", "Mailing list"], ["sitedel", "Account deletion"], ["flyers", "Local flyers"], ["places", "Places"], ["failedups", "Failed uploads"], ["switches", "Feature switches"], ["updates", "Force update"], ["speed", "Speed"], ["foryou", "For You report"], ["storage", "Video storage"], ["log", "Activity log"],
];
let current = "overview";
const counts = {};

function drawNav() {
  const nav = $("nav");
  nav.replaceChildren(...PAGES.map(([id, label]) => el("button", {
    class: id === current ? "on" : "", "data-page": id, onclick: () => go(id),
  }, label, counts[id] ? el("span", { class: "count", text: counts[id] }) : null)));
}

async function go(page) {
  current = page;
  try { history.replaceState(null, "", "#" + page); } catch (e) { /* ignore */ }
  drawNav();
  const main = $("main");
  main.replaceChildren(el("p", { class: "muted", text: "Loading…" }));
  try { await RENDER[page](main); }
  catch (e) { if (e.status !== 401) main.replaceChildren(el("div", { class: "card" }, el("p", { text: e.message }))); }
}

function head(title, sub) {
  return [el("h2", { text: title }), sub ? el("p", { class: "sub", text: sub }) : null];
}

// ------------------------------------------------------------ pages

const ACTION_TEXT = { none: "Nothing (just the message)", quick_post: "Make a quick post", wano_tv: "Wano TV",
  my_profile: "Their profile", settings: "Settings", categories: "Points categories", points: "Wano points",
  challenges: "Challenges (app 2.3.60+)", challenge: "One challenge (app 2.3.60+)",
  show_me: "Show me (app 2.3.76+)", find_friends: "Find friends (app 2.3.76+)", groups: "Groups (app 2.3.76+)",
  add_birthday: "Add birthday: opens the birthday picker (app 2.3.84 build 262+)" };
const FEATURES = {
  hire: ["Hire a creator (app 2.3.82)", "Businesses and people post paid jobs (\"Film my restaurant, 50,000 UGX\"); only Hire-ready creators apply (they met the numbers in Hire jobs > Rules and Wano approved their 3-video show reel), and a job can be Pro only; the poster picks one and a chat opens; the creator links the video; the poster confirms and both rate each other. Only accounts 7+ days old with a phone number post; their first 3 jobs wait in Hire jobs. Jobs asking for fees, airtime, mobile money, phone numbers or links are refused. Wano never holds or moves the money."],
  business: ["Business accounts and plan (website + app 2.3.82)", "Businesses apply for a free business account (adults, 7+ days old, with a phone); staff approve each one in Business & Promote. With this on, posting a Hire job needs an approved business: the first job is free, more need the Business plan. Orders and payment happen on wanoafrica.com/business only (never prices in the app). Phase 1: the business pays the mobile money number set under Prices and types the transaction ID; staff confirm."],
  promote: ["Promote: paid reach (app 2.3.82)", "An approved business pays to show one of its posts to a number of people (packages per country under Prices). Staff review each post first, then confirm the payment; it goes live in For You labelled \"Sponsored\" until that many people saw it (14 days max; what's left becomes credit). Never signed out, never on someone's first day, never under-18s, alcohol only to known adults, at most 1 in 8 posts and twice a day per person. Only apps 2.3.82+ get them. Needs Business accounts."],
  bring_in: ["Bring your videos (app 2.3.82)", "Creators post videos they first made for TikTok, Instagram, YouTube... marked \"First posted on TikTok · Mar 2026\". They reach the creator's followers but never get a new post's first audience, never fill the New tab, never enter challenges, never count for paid creators and never notify followers. 30 a day, 300 in all."],
  bring_batch: ["Bring in several videos at once (app 2.3.83)", "On Bring your videos, \"Choose up to 10 videos\": picked together, labelled once (app + month), made lighter on the phone and posted one after another, even if the app closes. Never more than what's left of 30 a day and 300 in all. Needs Bring your videos on."],
  rating_moments: ["Ask for ratings at good moments (app 2.3.84)", "Besides the 10th video in a feed session, the app asks for a store rating right after a post goes up and after following someone, and Settings gets \"Rate Wano\" (the store's own review page). Only the stores' own rating card, never a \"do you like Wano?\" first, nothing offered in return; at most once per app session, never with the notifications sheet, and only while the review setting for that platform is on. Apple shows its card at most 3 times a year per person."],
  mark_check: ["Watermark check (server)", "Every new video is read for another app's logo (TikTok, Instagram, CapCut, Likee...) and the @name on it. Their own name, or none readable: followers only, not pushed to strangers, and the creator is told to upload the clean version. Someone else's name: held for review (Creators coming over). Wano never removes another app's logo. Needs tesseract (installed in the server image)."],
  tiktok_verify: ["Verify with TikTok (app 2.3.82)", "Creators sign in with TikTok (official Login Kit) so Wano knows the account is theirs and can show \"Verified on TikTok · 120K followers\" on their profile, never added to Wano counts. Needs TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET on the server and Wano's TikTok developer app approved."],
  fan_link: ["Fan link (app 2.3.82)", "A creator's invite link becomes \"Follow @name on Wano\" for their TikTok/Instagram bio; anyone who joins through it follows them at once. Fan badge at 100 fans with a phone number. Needs Find friends."],
  founding: ["Founding Creators (app 2.3.82)", "The first 100 creators per country, approved in Creators coming over, get a numbered badge for good. Needs 18+, a phone, 3 new (not brought-in) videos in 60 days and no warnings. Can be taken back for reposting."],
  earn_page: ["How you earn page (app 2.3.82)", "One honest screen of every way creators grow and earn, each marked Open, Not yet or Coming. Never promises cash that's switched off."],
  search_suggest: ["Suggested searches (app 2.3.82)", "Before anyone types, search shows: their recent searches (kept on the phone only), trending hashtags this week (their country first, then Wano-wide), live challenges and creators to follow. A tag only trends when 3+ different creators used it; political, rude, held or removed posts never count. Creators shown are 16+, active, not followed or blocked. Off: the empty search screen as before."],
  system_inbox: ["System notifications (app 2.3.82)", "A pinned \"Wano\" row at the top of Notifications opens everything Wano told this person: warnings, removed posts or hidden comments, limits, appeal answers (with an Appeal button where allowed), videos that failed to upload, What's new announcements and a welcome note. Only their own notices, never text from other users. Off: Notifications as before."],
  sound_mix: ["Song and video sound don't fight (app 2.3.82)", "In the editor, picking a Wano song turns the video's own sound off so the song is clear (\"Song only\"), with one tap for \"Song + your voice\" (voice loud, song soft underneath) and Adjust for the sliders, now named \"Your video\" and \"Song\". Someone who already moved a slider keeps their own mix. Taking the song off brings the video's sound back. Off: video sound at 100% and the song at 50%, as before."],
  post_edit: ["Edit a post's caption (app 2.3.82)", "Creators can fix a post's title, words, hashtags and photo lines after posting (never the video). The first 15 minutes are free fixes with no label; after that 3 edits within 7 days, and the post shows \"Edited\". An edit can't add links, phone numbers, rude words or a live challenge's hashtag, and posts under review can't be edited. Wano keeps the last 10 versions for staff. Off: no Edit button."],
  soft_shade: ["Lighter backing behind post words (app 2.3.82)", "The dark box behind a post's name, title and words becomes a soft fade: see-through at the top, at least 55% dark behind the words (still easy to read on white pictures), and lighter than before, so captions people put in their videos and the bottom of the picture still show. Off: the dark box as before."],
  cover_frame: ["Choose a cover from the video (app 2.3.82)", "When posting a video, Edit cover opens Choose cover: slide along a strip of frames to pick the moment, add a short title on it (3 styles) if you like, or still pick a photo from the album. Frames come from the video on the phone, so no extra data. Off: album photos only, as before."],
  hire_front: ["\"Hire a creator\" up front (app 2.3.82)", "Jobs becomes \"Hire a creator\": the first chip on Discover, a choice on the + button, a card on approved business profiles, and a Hire button on Hire-ready creators' profiles that sends a job to that creator only (they get a push once the job is live). Only Hire-ready creators in the same country can be asked, never across a block; all the usual job checks stay. Needs Hire a creator on. Off: \"Jobs\" as before."],
  challenge_live: ["Challenges that look alive (app 2.3.82)", "Challenge pages lead with video: the example (or the top entry) plays muted for a few seconds, then waits for a tap (Cloudflare bills watched minutes). \"312 joined\" with a few faces (only people 16+ with a known birthday), views on every entry, tap an entry to swipe through all of them, and a Join button that stays on screen. The list shows the same joined line. Data saver: pictures only. Needs Challenges (visual). Off: as before."],
  fy_taste: ["For You learns what each person likes (server)", "For You looks at how this person watched in the last 3 days. Creators whose posts they watch to the end move up their feed; creators they swiped away in the first seconds twice or more (and never finished) move to the back, never removed. People they follow are never pushed back. Only their own watching counts, so nobody can push or bury a creator for others. Works with every app version. Off: as before."],
  feed_challenge: ["Challenges pop up in the feeds (app 2.3.83)", "Now and then a live challenge shows up as a full-screen card between posts in For You and New, and as a strip on top of Trending: a playing clip, faces of who joined, days left, Join / See entries / Not now. About 1 in 3 pages, never in the first 4 posts, at most 3 a day per person, never twice within 3 minutes, nothing on a brand-new person's first page. 'Not now' hides that challenge for 3 days; once someone posts to it they never see its card again. Sponsored challenges only in their countries. Needs Challenges (visual). Off: no cards."],
  install_source: ["Count installs by store (app 2.3.84)", "Each app tells Wano once, after sign-in, which store it came from: Google Play, Palm Store (TECNO, Infinix, itel phones) or the App Store. The Installs by store page counts accounts per store, new ones this week and how many have posted. Counts only: nobody sees anything different. An account keeps the first store it reports. Off: the app stays quiet and nothing is counted."],
  language_hop: ["Language feeds (app 2.3.84)", "Creators can say which language they speak in a post (Luganda, Swahili, Yoruba, Pidgin, French...), and viewers can open a feed of the newest videos in one language from the globe button, next to the countries. A post also counts when its creator tagged the language (#luganda, #kiswahili). Only languages with a full feed are listed. Off: nothing changes in the app."],
  app_language: ["App languages: French, Portuguese, Spanish, Kiswahili, Hausa, Yoruba, Igbo, Twi, Luganda, isiZulu, Amharic, Somali, Arabic (app 2.3.84)", "Settings gets App language: English, Français, Português, Español, Kiswahili, Hausa, Yorùbá, Igbo, Twi, Luganda, isiZulu, አማርኛ (Amharic), Soomaali or العربية (Arabic). Spanish, Somali and Arabic from build 260. Phones set to one of these open in it. The whole app is translated; anything not translated yet stays in English. Draft translations: keep this on testers only until native reviewers have checked each language. Off: everything stays English."],
  app_rtl: ["Arabic right to left (app 2.3.84, build 260)", "Needs App languages on. When someone uses the app in Arabic, the whole layout mirrors (menus, rows, back arrows on the right), as Arabic readers expect. It takes effect after they close and reopen the app, and the app tells them so. Turning this off puts them back to left to right at their next reopen. Off: Arabic words in the usual left-to-right layout."],
  feed_cards: ["More feed cards: Wano TV, announcements, sponsors (app 2.3.83)", "Cards you make on the Feed cards page (a Wano TV title with \"Watch on Wano TV\", an announcement from Wano, or a card always labelled \"Sponsored\") take turns with challenge cards in the same place between posts in For You and New. They share the same limits, so more kinds never means more cards; how often is set on the Feed cards page. Buttons only open places inside Wano or wanoafrica.com. A Wano TV card stops if the title is hidden; 16+/18+ titles only go to known adults. Sponsor cards can be limited to countries and to 18+, and never betting, loans, crypto or adult brands. Older apps never get these. Needs Challenges pop up in the feeds. Off: challenge cards only."],
  offline_pack: ["Watch without data (app 2.3.83)", "People who tap 'Save videos for no data' on Discover get today's pack on Wi-Fi: 8 short trending videos (up to 60 s) from their country, creators 16+ only. They play later with no data (Discover strip, and a button when the feed can't load), and the app shows how much data it saved. Only the newest pack stays on the phone; a removed or private post leaves the pack. Cost: Cloudflare counts each download as delivery minutes, watched or not, so it's opt-in, a phone only takes a new pack once it watched at least 2 of the last one, and at most 200 phones a day get a pack (at most about 1,600 Cloudflare minutes a day). Off: nothing is downloaded."],
  order_button: ["Order on WhatsApp (app 2.3.83)", "Approved business accounts add an Order button to their own video posts (from Edit post): what they sell and the price in their currency. Viewers tap Order and WhatsApp opens to the business's account phone number with the message ready. Wano never touches the money. The number is never shown in the feed, only handed out on a tap (20 a day per person). No loans, betting, crypto, fees, links or numbers in the item. At most 2 Order buttons per page of the feeds. Needs Business accounts. Off: no buttons."],
  momo_payouts: ["Payouts to mobile money (app 2.3.83)", "Creators pick their network (MTN MoMo, M-Pesa, Airtel Money, Orange Money, Wave, OPay…) and the number must be from their country (07… becomes +256 7…). In Payouts you see the network, can download a batch per network for bulk payment, and mark each paid with the network's transaction ID; the creator gets a push and sees 'Paid · MTN · ref …'. Wano never sends money by itself. Needs Cash earnings. Off: payouts as before."],
  tv_monthly_reports: ["Monthly Wano TV reports to owners", "On the 1st of every month (09:00 Kampala) each Wano TV title's owner gets last month's numbers by email: plays, watched to the end, average time watched, where viewers stop, My list adds, all-time plays and top countries (only countries with 20+ viewers). Real plays only; one person's repeat plays in a day count once. One report per title per month, never two. Owners are set in Wano TV owner reports. Off: no reports are sent."],
  chat_look: ["Chats and profiles that feel like the big apps (app 2.3.82)", "One bubble color for your messages in private chats and groups, owner announcements in groups shown as clean post cards, shared videos without a box around them, \"N here now\" under the group name, blurred previews instead of grey \"Tap to load\" blocks, preview cards for links (made by Wano's server, with the safe-link check), and on profiles one strong Follow button, Message as an outline, \"Show me…\" moved to the menu, scrolling badges, Videos / Reposts / Liked tabs and \"New\" instead of 0 views. Off: exactly as before."],
  ui_alive: ["The app answers every touch (app 2.3.82)", "Buttons and chips dip when pressed and spring back, meaningful taps get a light buzz (throttled, so mashing a button never shakes the phone non-stop), picked chips show a tick, cards get soft depth, and the tab bar gives a small hop and a green dot. People with Reduce Motion on get no movement. Off: exactly as before."],
  challenge_sponsor: ["Sponsored challenges (app 2.3.82)", "A brand pays Wano to run a challenge: \"Sponsored by\", its logo and the prize (which the brand pays the winners itself) show on the challenge. Set in Challenges > Sponsor. A sponsored challenge only shows in its countries; adults-only ones only to known adults. Betting, loans, crypto and adult brands are refused."],
  starter_boost: ["New creators: a guaranteed first audience (app 2.3.82)", "A creator's first 5 posts are shown to 50 For You viewers (not 10 or 30), go first among new posts, and reach viewers in the creator's own country first. Only creators with a known birthday. It's still a test: posts people skip stop there. The creator gets \"N people on Wano watched your video\" with the real count. Server only; every app version."],
  invite_posted: ["Invites pay when the friend posts (app 2.3.82)", "Invite points (50 instead of 20) come only when the invited friend posts a video that 10 people watched within 30 days, so empty accounts earn nothing. Points only, never cash. Needs Find friends."],
  feed_tune: ["Tune my feed (app 2.3.82)", "People pick topics they want more or less of (and \"less politics\") and countries they like. For You drops the \"less\" topics and puts the \"more\" ones and those countries first among what it already picked: it never adds posts For You wouldn't show."],
  country_hop: ["Hop between countries (app 2.3.82)", "A globe button on Home opens a list of countries; pick one to watch its newest posts, and hop to the next country from the top bar. Only countries with 20+ new posts in 14 days are listed."],
  music_plus: ["Music: preview, best part, artist credit (app 2.3.80+)", "In the sound list people hear a song before using it, pick which part plays (it starts at the chorus when Music library has it), and songs show the artist with a link to their Wano profile and streaming links. Credit artists in Music library first."],
  music_import: ["Music imports", "Admins can add M4A music and matching WebP covers. Existing tracks are never replaced. A post with a taken-down song is refused; a song the server can't find posts without music."],
  points: ["Wano points", "Creators earn points for real views on their posts."],
  boost: ["Boost", "Creators spend points to show a post to more people. Needs Wano points."],
  earnings: ["Cash earnings", "The monthly cash pool, the creator checklist and payouts. Needs Wano points."],
  replies: ["Replies and duets", "Reply to a post with your own video."],
  challenges: ["Challenges", "Hashtag challenges you create on the Challenges page."],
  sounds: ["Trending sounds", "Sound pages and the trending sounds list."],
  city: ["Local mix", "Popular posts in the viewer's city."],
  leaderboard: ["Leaderboards", "Top creators this week."],
  badges: ["Badges", "Badges on profiles."],
  tv_series: ["Wano TV series", "Series, seasons and episodes on Wano TV."],
  hashtags: ["Hashtag suggestions", "Suggestions while typing a caption, popular hashtags and video ideas."],
  home_ground: ["Home Ground", "Users represent a city and country: weekly country and city battles, local creator boards, weekly crowns."],
  picks: ["Wano Picks", "Posts you pick on the Wano Picks page show on Discover for 7 days; the creator gets a badge."],
  missions: ["Weekly missions", "Tasks like posting 3 times that earn boost points (never cash)."],
  creator_stats: ["Creator stats", "Views, likes, comments and shares per day, best posts and best time to post."],
  mentions: ["@mentions", "Name suggestions while typing @, tappable @names, and a notification to the person mentioned."],
  ai_label: ["AI disclosure", "Creators mark a post Made with AI; the label shows in the feed and people can report undisclosed AI."],
  messages: ["Messages", "In-house messaging: chats between people who follow each other, message requests from others, shared posts, reports to this page."],
  feed_fx: ["Livelier feeds", "Tap effects, drag-to-seek, sound disc, top comment, local reactions (+1 your city, Eish, Ayaa), Trending as a chart with ranks and country chips."],
  profile_plus: ["Profile extras", "Wano passport chips (city, rank, points, tier), compact buttons, \"Followed by\" faces and Play all on profiles."],
  tv_plus: ["Wano TV extras", "Poster rows, Top 10, Continue watching with resume, next episode, My List and share on Wano TV."],
  perf: ["Speed measurement", "The app reports how long the first video, each video and each feed page take, and buffering, by country and Wi-Fi/mobile. Nothing personal is kept. See the Speed page."],
  instant_feed: ["Instant feed", "On opening the app, the New feed starts with the videos the person had loaded but not reached last time (saved on their phone, up to 8, for 12 hours), then the newest posts. Needs app 2.3.23 or later. App 2.3.64 and later: at most 3, for 2 hours, never the same post twice, and the newest replace them if they arrive within a few seconds. Leave OFF until most people have 2.3.64 (older apps showed the same few posts at every launch)."],
  gzip_api: ["Compressed replies", "The server sends app data compressed: a feed page is about 7 KB instead of 34 KB. Works for every app version already installed. Turn off at once if anything looks wrong."],
  msg_lite: ["Light messages", "Messages use far less data: chats only fetch new messages, checks slow down and pause when the app is in the background, and a push brings a new message in at once. Needs app 2.3.24 or later."],
  wide_fill: ["Fill around wide videos", "Wide (landscape) videos get their own cover picture, blurred, above and below instead of black bands, and a small fullscreen button instead of the \"Fullscreen\" label. No extra data (the cover is already downloaded). Needs app 2.3.39."],
  quiet_counts: ["Hide zero counts", "Like, comment and reply counts show from 1 up; a \"0\" under a button is hidden (85% of posts showed \"0\" comments). Creators still see every number in Your stats. Needs app 2.3.39."],
  follow_plus: ["Follow with +", "A small green-to-orange \"+\" on the creator's picture while you don't follow them, instead of the Follow / Following pill on posts and Discover tiles (one tap on \"Following\" used to unfollow). Unfollow from the profile. Needs app 2.3.39."],
  dark_nav: ["Dark bottom bar on videos", "On Home and Wano TV the bottom bar is Wano's dark charcoal instead of a white card over the video; Wano green stays the active colour. Other screens keep the white bar. Needs app 2.3.39."],
  photo_full: ["Full-screen photos", "Photo posts use the whole screen like videos (dark header and caption over the picture) instead of a white header and white panel around a smaller photo. Needs app 2.3.40."],
  photo_zoom: ["Pinch to zoom photos (Android)", "Two fingers zoom into a photo post on Android, letting go springs back. iPhone already zooms. Needs app 2.3.39."],
  post_writing: ["Posts: writing", "Photo posts can carry a write-up of up to 5,000 characters, a line under each photo, a colour card for posts with words and no photos, and the language they're written in. Cards, and long posts with the new writing, open once an account is 3 days old and one of its posts has had 5 views. Posts that read as political stay on the profile and with followers but are kept out of For You, New (for people who don't follow the writer), Trending and first viewers; see the Political posts page. Edits are checked the same way. Needs the new app; old apps show these as normal photo posts. (Phone numbers and email addresses are hidden on wanoafrica.com and in link previews whether this is on or off.)"],
  paid_spread: ["Spread out paid creators' posts", "For creators on the Paid creators page only: when they post more than their daily limit (2) in a day, the extra posts aren't published at once. They're saved as scheduled posts and go out 2 a day (10:00 and 19:00 their time) on the following days, and count on the day they go out. The creator gets one message that day saying so; the posts are under Scheduled posts, where they can still edit or cancel them. Replies, private and unlisted posts and posts they scheduled themselves are never moved. Ordinary users are never affected. Server only."],
  paid_creators: ["Paid creator reminders", "Creators on the Paid creators page get a push when they reach 5, 10 and 15 videos, when they hit their target, applause each time they go past it, a heads-up when they post more in a day than counts, and a nudge after 3 days without a post (one message a day at most, never at night). Admins get a Monday-morning summary. The Paid creators page works with this off; only the messages wait for it. Server only: works on every app version."],
  upload_retry: ["Keep trying broken uploads", "When a video upload breaks (weak signal, app closed), the app starts it again on the same Cloudflare upload, which carries on from what already arrived, up to 6 tries within 22 hours, instead of the post silently failing. About 1 upload in 7 broke this way in November 2026. The file stays on the phone until it's done. Needs app 2.3.42."],
  places: ["Places and areas", "People search a big list of towns and neighbourhoods (Ntinda, Kololo, Yaba...) and pick their area; flyers can then aim at a circle round a place (0.5, 1, 3 or 10 km). The old Home Ground city list and battles don't change. An area is picked by the person, never read from the phone's location. Tidy the list on the Places page first. Needs a new app version for people to pick an area."],
  flyers: ["Local flyers", "Businesses' flyers in the Wano TV ticket's spot on shorts (Sponsored, with a WhatsApp, Call or Visit button), made on the Local flyers page. Shown only in the countries and cities picked; never to under-18s or logged-out people; drinks only to people whose birthday shows 18+. TV and flyers share the same limits: never in the first 5 posts, 8 posts apart, 2 a session. Needs app 2.3.37."],
  msg_plus: ["Message extras", "In chats: long-press a message to react (one of 6 emojis), reply to it, edit your own (15 minutes, shows \"edited\") or delete it for everyone (1 hour, shows \"This message was deleted\"). Messages typed with no signal send when it comes back. The original text of edited or deleted messages is kept privately for 30 days so reports still show what was said. Needs app 2.3.37."],
  msg_voice: ["Voice messages", "Hold the mic in a chat to send a voice message, up to 2 minutes (about 30 KB for 10 seconds). Not allowed in message requests until they're accepted. Needs app 2.3.37; older apps see \"Voice message (update Wano to listen)\"."],
  phone_signup: ["Phone sign-up", "A \"Sign up with phone number\" button on the first screen: the code comes by WhatsApp (each one costs a few cents through Twilio). While on, WhatsApp codes are capped at 400 a day in total and 20 an hour from one network, so a script can't run up the bill; when the cap is hit people are told to use email. Needs app 2.3.36."],
  code_login: ["Sign in with a code", "\"Email me a code instead\" on the sign-in screen: a 6-digit code to the account's email (or WhatsApp if it has no email, or they typed their phone number). For people who forgot their password. Codes last 10 minutes, die after 5 wrong tries, 10 a day per account. Needs app 2.3.36."],
  signup_names: ["Fairer sign-up", "Fixes for people refused at sign-up, mostly on the old 2.1.1 app. A username with a space (\"Nkanda Rita\") is refused at the email/WhatsApp code step with a tip (\"Try Nkanda_Rita\") instead of after all the steps; stray spaces around a username are dropped. A blank Display Name becomes the username. Names like Essex, Dickson, Hancock or Lucumba are no longer refused as rude: short words (sex, cum, dick, cock, rape, nude) only count as whole words in a display name. Works for every app version already installed."],
  whats_new: ["What's new", "In-app announcements you write on the What's new page: one a day at most, each once per person, never to accounts under 3 days old, only when its feature is on and the app is new enough. A small card over the feed that never pauses a video, with a button that opens the feature. Needs app 2.3.28."],
  age_check: ["Birthday check", "People whose saved birthday makes them under 18 get a gentle \"Is your birthday right?\" (Fix / It's right / Later), and are asked again when they try to message. A birthday can be corrected once (13 to 110). Needs app 2.3.28."],
  quick_posts: ["Quick posts", "The ring around a creator's photo: Wano Voice notes (up to 30 s, about 30 KB) and Status cards (text on colour). Gone after 24 hours, 3 at a time. Under-18s: cards only, seen by their followers only. 3 reports hide one until you look (Reported quick posts). Needs app 2.3.26."],
  tv_strip: ["Wano TV strip", "A small dark ticket (poster, title, Watch) slides in above the caption on some videos, pointing at Wano TV (any video from app 2.3.27, Wano's house accounts on 2.3.26): after half the video has played, never in the first 5 posts, at most twice a session, gone after 6 seconds. Counts on the Wano TV strip page. Needs app 2.3.25."],
  more_categories: ["More categories", "16 points categories instead of 6 (Fashion & beauty, Health, Faith, Tech & gaming...), a Suggest a category button, and posts reported as false information by 2 people stop earning. See the Categories page. Works for every app version; the Suggest button needs app 2.3.25."],
  content_guide: ["What we look for", "Shows creators the standard for a Wano Pick and Wano TV under the Road to Wano TV, with a Submit your film link. Needs app 2.3.25."],
  clear_icons: ["Clearer icons", "Icons and tab names stay readable on bright videos (a thin dark edge and a soft top fade, measured at 3:1 or better on pure white), and Messages becomes two chat bubbles instead of a paper plane. Needs app 2.3.24 or later."],
  recombee_fast: ["Faster For You (Recombee)", "The server keeps its connections to Recombee open instead of opening a new one for every call (the Recombee step was 0.6-1 s of every For You page), asks for 60 picks instead of 100, and sends view signals in the background. Works for every app version. Check Recombee health: GET /api/v1/recombee/health."],
  recombee_tune: ["Better For You picks (Recombee)", "Recombee stops pushing down good picks the viewer was never shown (rotation 0.5 to 0.1). Compare personal vs popular watch rates on the For You report a few days after turning it on. Works for every app version."],
  tv_info: ["Wano TV: true facts and films from home", "App 2.3.63. Each title shows what's true: HD or SD, subtitles, minutes and roughly how much data it uses (instead of the old Dolby/4K picture), where it's from (flag) and its language. Home gets Films from Nigeria, Tanzania, Cameroon… rows and Search browses by country. Rows with under 3 titles hide; small heart counts (under 10) hide; episode times show in the viewer's own time; upcoming episodes appear in Coming soon. Fill in Countries and Languages on each title."],
  tv_data_saver: ["Wano TV: cheap on data", "App 2.3.63. On mobile data with the app's Data saver on (the default), films start at 360p (about 8 MB a minute) instead of Auto; on Wi-Fi, Auto as before. Anyone can still pick a quality."],
  tv_parts: ["Wano TV: episodes from one film", "App 2.3.63. Films with episodes saved on the title (Admin > Wano TV titles > Episodes from one film) can be watched as episodes or as the full film. An episode is a time range of the same film: nothing is copied or uploaded again."],
  tv_clip_it: ["Wano TV: Clip it", "App 2.3.63. Viewers post 5-60 seconds of a film to their feed, with \"Watch the full film\". Only titles marked \"Viewers may post clips\" (check the licence), on Cloudflare, rated All or 13+. Same limits as posting, 5 clips a day."],
  tv_story: ["Wano TV: Finish the Story", "App 2.3.63. A title linked to a challenge (on the title: Finish the Story) shows \"The next episode is yours\": fans post their version with the hashtag. Pick the winner (18+) on the title and it shows a winner banner."],
  recombee_detail: ["Opened-post signal (Recombee)", "Each post someone watches in the feed is also sent to Recombee as \"opened this post\", with the For You recommendation it came from, as Recombee asks. Better personal picks and a true success rate on the Recombee dashboard. Works for every app version. Staff never count."],
  recombee_eu: ["For You from Europe (Recombee)", "For You asks the new EU Recombee database (about 4x faster from our server) instead of the US one. Every write still goes to both, so turning it off goes straight back with nothing lost. If the EU database can't answer, the US one does. Check: GET /api/v1/recombee/health (answering: eu-west). Works for every app version."],
  groups_staff: ["Groups: staff preview", "While Groups is off, Wano's staff accounts (admins and moderators) can use groups in the live app to try them; everyone else still sees nothing. Needs app 2.3.76 (older apps only show groups when Groups itself is on)."],
  groups_safety: ["Groups: safety after the pressure tests", "Server now, app 2.3.77 shows the new parts. Scam strikes count across every group (3 in a day mutes the sender in all their groups); a new member's first day is 5 messages an hour; slow mode; a Hello card with each group's rules; new members start on Mentions and replies; bulk approve; every report gets an answer the reporter sees; 2 people's \"may be under 18\" reports pause the account from groups until staff look. Off: as before."],
  chat_media: ["Photos and videos in chats (app 2.3.78)", "Groups and DMs: up to 10 photos or one video (60 s) at a time. The server re-saves every file clean (no location or camera data), checks nudity, reads words and QR codes in pictures for the scam shield, refuses known child-abuse pictures (Abuse picture check), and deletes files when messages or accounts go. No photos in a group member's first day; 30 photos and 6 videos an hour. Until the Abuse picture check is ready, only Wano staff can send photos and videos. On mobile data they load on tap."],
  error_reports: ["App error reports (app 2.3.78, build 239)", "When the app crashes or shows \"Something went wrong\", it sends the error message and where it happened (no names, no IDs, no tokens), so we can see which screen broke (read from Admin through /client-errors/admin). Before switching on, add \"Crash logs\" to Google Play's Data safety and Apple's privacy labels. Off: nothing is sent."],
  tv_redesign: ["Wano TV in Wano's look (app 2.3.79, build 240)", "Wano TV opens with the WANO TV top bar, one featured title (real tags only, what it costs in data, Start watching plays straight away), green accent words in row headings, and Meet the makers higher on each title. Needs tv_plus. Off: Wano TV looks as it does today."],
  groups_polish: ["Groups: easier to find (app 2.3.78, build 238)", "A Groups button on Home and Discover, a one-time \"Join your country's group\" card on Discover, shared videos in chats show who made them and how long they are, a preview of a group's latest videos before you join, and a one-tap \"Say hi 👋\" for new members. Off: as before."],
  groups_more: ["Groups: more tools (app 2.3.78)", "Edit your message (15 min), forward to up to 5 chats (Forwarded / Shared many times), admins mark Not confirmed, events with I'm going and a reminder, a media tab, search, @mention list (5 a message, @everyone for admins), the admins' week card, report reasons including This is me / private photo, and a note on a stranger's DM request. Off: 2.3.77."],
  groups_prompt: ["Groups: Wano's question of the week", "Every Monday @WanoTeam asks one question in each of Wano's own groups (country, diaspora, football, music, other). Server only."],
  groups_roundup: ["Groups: daily round-up", "From 17:00 UTC, members on Mentions and replies get one notification a day: 12 new messages today in Kenya on Wano (only when 3 or more). Server only."],
  abuse_hash: ["Abuse picture check (PhotoDNA)", "Checks every chat photo and video against Microsoft PhotoDNA's list of known child-abuse pictures. Needs the PHOTODNA_KEY from Microsoft on the server first. While it's on and Microsoft can't be reached, photos are refused. Turning this on lets everyone (not only staff) send photos and videos when Photos and videos in chats is on."],
  settings_tidy: ["Tidy Settings (app 2.3.76 build 235+)", "Moves Find friends, Wano points, Top creators, Challenges, Trending sounds, Your city, Requests to film and Show me out of Settings to where people look for them: Profile (Find friends button, points chip), Explore (Top creators, Challenges, Sounds, Your city) and the Inbox (Requests to film, Show me). Settings keeps only settings. Off: everything stays in Settings as before."],
  groups_live: ["Groups: reactions, replies, polls, pins", "App 2.3.77: react with one of six emoji, reply to a message, polls (2-4 answers, 1 or 7 days), one pinned message per group, and Today in this group (what's new since you last looked). Off: those calls return 404 and older apps never see them."],
  groups_v2: ["Groups: new look", "App 2.3.76: groups and chats together in one Inbox, a + New sheet (message, start a group from an idea, find one near you), groups near you with recent videos, 'Ask to join' wording, and under a video its creator shared in a listed group, 'Shared in a group · Ask to join'. Only shows where Groups is available (Groups on, or staff with the preview). Off: 2.3.75's screens."],
  follow_nudge: ["Follow button in videos", "App 2.3.76: after someone watches 2 posts from the same creator in For You, a small 'You keep watching @name · Follow' button. Signed-in only, never for creators who aren't known adults (birthday known, 18+), never twice for the same creator, at most 3 a day."],
  why_labels: ["Why you're seeing this", "App 2.3.76: a small line on For You posts saying why it's there, only what Wano knows for sure: From someone you follow, Popular in (your country), Popular near you, New on Wano, Suggested for you, Boosted post. Nothing on a post someone opened from a link."],
  feed_mix: ["For You: real mix", "The app asks for 5 posts at a time, and For You only made room for new, trending, following and local posts on pages of 6 or more, so the mix half of the test was all Recombee (7 days to 17 Dec 2026: 0 following and 0 local posts shown). On: each source gets its share on average (one slot on some pages, none on others), at least one Recombee pick stays on every page, people who follow 5+ accounts get 15% from them instead of 5%, signed-out viewers get no brand-new untested posts, and viewers outside Africa (diaspora) get Wano-wide trending instead of their country's. Only the mix half of viewers changes; control stays Recombee only. Check: GET /api/v1/metrics/for-you (watch rate per source and variant). Works for every app version."],
  recombee_quick: ["Recombee: don't wait", "For You waits at most 2 seconds for Recombee (instead of 5). If Recombee is slow, the page fills from Wano's own picks (people you follow, local, popular) so nobody stares at a loading screen; and a slow next page isn't asked twice. Recombee's slowest For You answer on 1-2 Dec 2026 was 1.3 s, so normally nothing changes. Check: GET /api/v1/recombee/health (Recommend* failures; a timeout counts as a failure). Works for every app version."],
  photo_clean: ["Photos: clean on upload", "Photos are tidied as they're uploaded, before they go on the public CDN: the GPS position and other camera data are removed (on 4 Dec, 3 of 119 recent photos still showed where they were taken), iPhone HEIC photos become JPEGs every browser and WhatsApp can show, and photos bigger than 2160 px or 1.5 MB are made smaller (JPEG, quality 85). Stickers and logos with see-through parts, animated GIFs and small clean JPEGs are stored as sent. If anything goes wrong the photo is stored as sent, so uploads never fail because of this. Works for every app version. Photos already uploaded aren't changed."],
  share_photo_small: ["Share pages: small photos", "Photo posts' pages on wanoafrica.com show the small copies of the photos (about 100-200 KB instead of up to 3 MB) once they're made, and their WhatsApp/Facebook preview picture is a small JPEG (about 720 px, no camera data) that WhatsApp always shows; before, a big or iPhone HEIC photo could leave the preview blank. Works for every app version."],
  share_more_videos: ["Share pages: more videos", "A shared video's page on wanoafrica.com keeps the 'Watch on Wano' button on screen and shows six more popular Wano videos (only creators with a known birthday, 16+). Tapping one opens it in the app, or the store if Wano isn't installed. Works for every app version."],
  nudity_check: ["Nudity check: look and list", "(Stricter since 17 Dec: weak single-still flags dropped; Wano and staff accounts are listed but never hidden or paused.) A detector on our own server looks at a frame every 4 seconds of every new video (up to 15), every photo, and new profile pictures, and reads captions, hashtags and bios for porn words and adult-site addresses; then it works back through older posts. What looks like nudity shows in Reported posts with what it saw. Nothing is hidden with only this switch on."],
  nudity_hold: ["Nudity check: also hide", "Needs 'Nudity check: look and list'. A post the checker is sure about is hidden for review, like a post with 3 reports; a profile picture or bio it is sure about is hidden; someone with 2 posts hidden in 30 days can't post for 24 hours. It never deletes or bans: you decide in Reported posts. It makes mistakes (traditional dress, breastfeeding), so check what it hides."],
  photo_shrink: ["Photos: smaller uploads (app)", "App 2.3.67+: photos are made into a 1080 x 1350 JPEG on the phone before they're uploaded, instead of sending the phone's original (1 in 5 recent photos was over 2 MB). Faster and cheaper to post on mobile data, and fewer failed uploads on a weak signal. If the phone can't shrink a photo, the original is sent as before. Older apps ignore this."],
  studio_photos: ["Studio: photo posts", "Admin > Studio can make photo posts for house accounts, as well as videos: 1-10 photos, words up to 5,000 characters, a line under each photo and the language, like Posts in the app. Photos are cleaned as they're uploaded (no GPS or camera data). Nothing goes live until an admin approves it. Admin only: the app doesn't change."],
  upload_early: ["Faster posting (app)", "App 2.3.70+: a video starts compressing as soon as the post screen opens, while the person writes, so tapping Post goes straight to the upload. On mobile data the video is sent in 720p at 2.5 Mbps (instead of 1080p at 5 Mbps) in 5 MB pieces (instead of 16 MB), so a dropped signal loses less, and the post screen shows about how many MB it will use. On Wi-Fi: full quality as before. Check Speed > 'Tap Post → can leave the screen' and Failed uploads > Posting attempts. Older apps ignore this."],
  flyer_priority: ["Ad placement from Admin (app)", "App 2.3.73+: phones follow the Wano TV strip page's numbers (posts before the first, posts between two, a session's maximum, seconds shown) within the app's safety limits: at least 1 post before the first, 2 between any two, at most 5 a session. A flyer ticked 'Paid campaign' goes ahead of Wano TV, and gets the slot on its reserved posts. Still applies: 3 pop-ups a day per person, and someone who closes them 3 times in a week stops seeing them. Off: phones keep their own tighter limits (after 3 posts, 4 apart, at most 3) and paid flyers take turns with Wano TV like any other. Older apps ignore this."],
  status_share: ["Post to WhatsApp Status (app)", "App 2.3.74+: the share sheet gets \"Post to your Status\". The server makes a copy of the video with a small \"Wano · @creator\" mark and a 2-second Wano card at the end (@creator, wanoafrica.com), and the phone hands it to WhatsApp Status, TikTok, Instagram or saves it. Videos only (up to 3 minutes), public and live, from creators with a known birthday of 18 or more; creators can turn it off for their videos in Settings. Made on this server with ffmpeg, one at a time at low priority; each file is reused for everyone. Counted under Admin > WhatsApp as \"Video to Status\". Off: no button; older apps ignore this."],
  guest_first: ["Open straight into videos (app)", "App 2.3.74+: someone opening Wano for the first time, or not signed in, goes straight to the feed instead of the welcome screen; Wano asks them to sign up when they like, follow, comment or post. The phone checks this switch during the launch animation, so it works on the very first launch. Off: the welcome screen first, as before. Older apps ignore this."],
  show_me: ["Show me: requests to film (app)", "App 2.3.75+: people ask a place (\"Show me Kumi\") or a creator to film something, tap \"Me too\" on others' requests, and get every answer: a push, a banner and a \"Your answers\" row. Only creators 18+ with a known birthday can be asked or film place requests; creators can turn requests off. Place requests go to creators whose area is in that town, then nearby after 3 days, then the country, then everyone. Every request is checked like a comment; asks about homes, bodies or private details are refused; new accounts' requests wait in Admin > Show me. Requests close after 14 days. Answer videos carry \"Requested from London · 23 waiting\" in the feeds. The WhatsApp page lets anyone vote without an account. Off: no button, no routes; older apps ignore this."],
  find_friends: ["Find friends and invites (app)", "App 2.3.75+: after asking, the phone scrambles each contact's number (sha256) and sends only that; Wano shows which contacts are on Wano with their latest video. The scrambled numbers are not kept. Only accounts 16+ with a known birthday who allow it (Settings: \"Let people with my number find me\") are shown; blocks are respected. Invite links give the inviter 20 boost points when someone new joins, up to 20 a month; points only, never cash. Off: no screen, no routes; older apps ignore this."],
  status_link: ["Status link (app)", "App 2.3.75+: Post to Status also copies the video's Wano link, and the app shows \"Link copied: paste it as your caption\" so the Status has a link people can tap (WhatsApp doesn't make the @handle on the video tappable). Needs status_share. Off: as in 2.3.74; older apps ignore this."],
  fast_open: ["Open without the logo screen (app)", "App 2.3.75+: drops the animated Wano logo screen; the phone's own start screen stays until the first video is ready, with no extra wait at launch. Off: the logo screen as before. Older apps ignore this."],
  groups: ["Community groups (app) - LAWYER REVIEW FIRST", "App 2.3.75+: groups of up to 256 adults (18+ with a known birthday) with text, voice notes and Wano posts. Members see Wano names, never phone numbers. Scam shield: messages asking for money, mobile money, investments, prizes or loans, or carrying phone numbers, show a red warning and Report; people in a group under 24 hours can't post links or numbers; 3 flagged messages in a day mutes the sender for 24 hours and lands in Admin. Admin tools: approve, remove, ban, mute, delete, admins-only posting, links off, stop the invite link. Directory by town and topic; WhatsApp page /g/<code> shows name, size, welcome and this week's shared posts, never messages or members. Only Wano staff set Verified. Keep OFF until the lawyer has reviewed it."],
  winback_email: ["Win-back email (one ever)", "One email from \"The Wano Team\" (replies to the mailer inbox) to people away 2+ weeks: what's new, a link to the app, one-tap unsubscribe. Once per person ever, in their daytime, never staff or known under-18s, never anyone who unsubscribed. Goes out in steps you choose on What's new > Win-back: 1%, then 10%, then everyone. Turn on only after 2.3.75 is public in both stores."],
  winback_push: ["Win-back push (one ever)", "One push \"Wano got faster\" to people away 15 days to 6 months who still have the app. Once per person ever, in their evening, never in quiet hours or to staff, counts toward the day's new-post limit. Steps 1%, 10%, everyone on What's new > Win-back. Turn on only after 2.3.75 is public in both stores."],
  post_offline: ["Post offline, send later (app)", "App 2.3.71+: with no signal when someone taps Post, the post is kept on the phone and sends itself when the connection is back (at launch, when the app is opened again, or when the network returns). Photos, single videos and Posts; joining clips still needs a connection. A post that can't go within 3 days is removed with a message. If a weak signal makes the phone send the same post twice, the server keeps one post. Off: no signal means the post fails, as before. Older apps ignore this."],
  recombee_eu_only: ["Recombee: Europe only", "With For You from Europe on: the EU database is the only one. Nothing is copied to the old US database or asked of it any more, so it can be deleted in Recombee's admin. Turning this off starts copying again (anything learned while it was on is only in the EU database). Check: GET /api/v1/recombee/health (eu_only: true, copying_to: null). Works for every app version."],
  lean_preload: ["Lighter preloading (iPhone)", "iPhones load the next 2 videos instead of 5, and read only about 10 seconds ahead in a video. About half the minutes Cloudflare billed in November were never watched. Android already loads 2. Needs app 2.3.43."],
  loop_cap: ["Stop after 3 loops", "A video plays 3 times, then pauses with the play button up (a tap plays 3 more). Each loop was downloaded and billed again: short clips were billed 1.46 full plays per view. Watch the For You report after turning it on. Needs app 2.3.43."],
  tv_age_gate: ["Wano TV: age ratings", "Titles rated above someone's age (16+, 18+…) are left out of Wano TV, History, the feed strip and downloads for accounts whose birthday makes them under that age. Unknown birthdays count as adult. Server only: works for every app version."],
  tv_loves: ["Wano TV: hearts", "A heart on each title, with the count. Needs the next app build."],
  tv_trailer_upload: ["Wano TV: upload trailers from Admin", "Admin only. Each title gets a Trailer box with \"Upload trailer to Cloudflare\": pick the trailer file, then press Check trailer; once Cloudflare has it ready, it becomes the title's trailer (link and length filled in). Trailers are public, like the ones on Spaces. The titles list shows \"no trailer\" for any title without one."],
  tv_film_premiere: ["Wano TV: films premiere by themselves", "Server only, every app version. A film set to Coming soon with an \"Automatic premiere (UTC)\" time goes Live by itself at that time, if nothing is missing (the Ready? column says ✓), and everyone who tapped Remind me gets the same notification as pressing Live. Series already do this. Off: films only go Live when someone presses Live."],
  lang_chip: ["Language chip before sign-in (app 2.3.84 build 265+)", "The app's language one tap away on the welcome, Get started and Log in screens (a globe chip), instead of only in Settings. Needs App language on."],
  lang_offer: ["Offer your country's languages once (app 2.3.84 build 265+)", "Once, on Discover, people still on English are offered their country's languages (Uganda: Luganda, Kiswahili; Nigeria: Yoruba, Hausa, Igbo; Ghana: Twi; ...). One tap switches; No thanks never asks again. Needs App language on."],
  save_data_ask: ["Save data? once on mobile data (app 2.3.84 build 265+)", "Once, for someone on mobile data, Discover offers Save videos for no data (a few videos saved on Wi-Fi, watched later for free). Never on Wi-Fi. Needs Save videos for no data (offline_pack) on."],
  friends_first: ["Find friends right after sign-up (app 2.3.84 build 265+)", "After signing up, Find friends opens over the feed, so a new person starts with people they know. They can go straight back; contacts are read only after they tap Find my friends. Needs Find friends on."],
  profile_scheduled: ["Scheduled posts on your profile (app 2.3.84 build 265+)", "On your own profile, \"3 scheduled posts\" next to your videos, opening the list (it was only in Settings). Nothing shows when none are waiting."],
  send_video: ["Send the video (app 2.3.84 build 265+)", "The share sheet's Status row becomes \"Send the video\": the marked copy (Wano · @creator, Wano card at the end) to a chat, a group or Status, with its size (about 13 MB for 90 seconds). WhatsApp link stays first. Same rules as Status copies: only where Share to Status is allowed."],
  get_qr: ["Scan to get Wano (app 2.3.84 build 265+)", "A QR code on your own profile that opens wanoafrica.com/app (the right app store), for showing a friend next to you or at events. Made on the phone: no data, no server."],
  painted_art: ["Painted celebration pictures (app 2.3.84 build 266+)", "Celebrations show the painted pictures (with real waving flags on national days) in place of the simpler drawings. Needs build 266. Off: the app keeps the drawings."],
  celebrations: ["Celebrations (app 2.3.84 build 265+)", "The celebrations calendar in the app: a Coming up row on Discover, a page for each celebration with its picture (it builds up day by day and moves on the day), greeting cards, reminders, lights by country and Passport stamps. Each celebration comes on by itself as its date gets near (Coming up shows one day at a time: the next celebration, or the ones that fall on that same day, at most 3; your own country's day first when it's within a week; See all has the year) with a ready-made English greeting; the team can pause any one on the Celebrations page. Stamp points are a grant (boosts only, never the cash pool), once per celebration, for a post still up after a day from a phone-verified account. Off: nothing shows and older apps never see it."],
  post_share_ask: ["After posting: share your video", "App 2.3.84 (build 264). When a creator's new video can be watched, a card says \"Your video is live\" with Share to Status and Send on WhatsApp, showing only the shares that work for them (Status: adults with a known birthday; link: 16+). Only for their own new posts, once each."],
  data_meter: ["Data meter in Settings", "App 2.3.84 (build 262). Settings > Data shows \"Videos used about N MB today\": an estimate from seconds watched times the quality played, kept on the phone and never sent. Resets at midnight."],
  slim_upload: ["Smaller uploads on slow mobile data", "App 2.3.84 (build 262), with upload_early on. On mobile data, a video post is made 540p at 1.5 Mbps (instead of 720p at 2.5 Mbps) when the phone's videos have been slow to start lately, or when the post would be over 12 MB even at 720p. Posts that never finished averaged 15 MB."],
  picker_help: ["Gallery: choose from your files", "App 2.3.84 (build 262). The upload gallery offers the phone's own picker (\"Can't find your video? Choose from your files\"): at the top on Android 8/9, where some people saw only photos, and whenever the gallery is empty or access was refused."],
  code_help: ["Code screen: check Spam", "App 2.3.84 (build 262). The sign-up and sign-in code screen tells people who used an email to look in Spam or Promotions, and confirms when a new code is sent."],
  lean_memory: ["Lighter memory on Android", "App 2.3.84 (build 262). When Wano goes to the background on Android, the pictures held in memory are let go (they reload from the phone's copy). Aimed at the top Android crash, running out of memory."],
  quick_first: ["Fast first video", "App 2.3.84 (build 262). While the app opens, it connects to the video host early, and the first video of each launch asks for one smaller copy (sized to how the phone's recent videos went; 480p-ish on good African connections, 240p on poor ones). Later videos unchanged. Speed: Admin > Speed, open_video and first_video."],
  signup_birthday: ["Sign-up asks for a birthday", "App 2.3.84 (build 262). New accounts pick their birthday when signing up; under 13 can't sign up (and that phone can't try again for a day). Nothing changes in older apps."],
  teen_reach: ["Teens: under-16s stay out of For You, New and Trending", "Server only, every app version. Like TikTok: videos by creators whose birthday makes them under 16 are shown only to people who follow them (and on their profile), not to strangers in For You, New or Trending, and nobody else can use them for replies or duets. Unknown birthdays count as adult."],
  tv_coming_soon: ["Wano TV: Coming soon", "Titles set to Coming soon in Wano TV titles show in their own row with Remind me; going Live sends those people a notification. Needs the next app build."],
  tv_clips: ["Wano TV: clips in the feed", "Feed posts linked to a title (Wano TV titles > Clips) show a Watch the full film button. Needs the next app build."],
  tv_downloads: ["Wano TV: downloads", "Download a film to watch with no data (signed-in people, 20 a day, kept 30 days in the app). Only titles with an offline copy. Needs the next app build."],
  tv_pip: ["Wano TV: picture in picture", "A film keeps playing in a small window when you leave the app or check a message. Needs the next app build."],
  tv_player_plus: ["Wano TV: player extras", "Choose the subtitle language, and when a film ends suggest another one (series already roll into the next episode). Needs the next app build."],
  data_saver: ["Data saver on mobile data", "On mobile data, videos play in standard quality (about 480p, at most ~22 MB a minute instead of up to 61 MB); people can turn on \"HD on mobile data\" in Settings. Wi-Fi is unchanged. Doesn't change the Cloudflare bill. Needs app 2.3.43."],
  fast_start: ["Faster start on slow connections", "For places where videos are slow to start (Uganda median 3 s, Kenya 5 s vs 0.1 s in the US). Android starts a video after 1 s of it has arrived instead of 2.5 s and resumes after a pause sooner. Each phone measures its own connection: the slower it is, the smaller the video (about 480p when videos take over 2 s to start, 360p over 4 s, the smallest copy over 8 s), back to full quality when starts are quick. Less waiting and less data. \"HD on mobile data\" is respected. Needs app 2.3.58."],
  challenge_fair: ["Fair challenge scoring", "Challenges created while this is on are scored so they can't be bought: only accounts at least 3 days old count (never the creator), each viewer once, signed-out views at a tenth with a cap, one point-earning comment per person, held comments never count. A post enters one challenge, and not with more than 10 hashtags. Admin accounts never rank. The board freezes at the end time. Challenges made before keep their old scoring. Works for every app version (the hashtag still enters)."],
  reaction_country: ["Reactions by country", "People who haven't set a Home Ground city react \"+1 Uganda\" (their account's country) instead of being asked to pick a city, and a post whose creator has no city shows \"📍 Uganda · 3 reactions here\". Cities still win when set."],
  post_limits: ["Posting limits", "One account can post at most 30 times an hour and 100 times a day (ordinary, photo, scheduled and multi-clip posts together), so a script can't flood feeds or fill our Cloudflare storage. Far above what real creators post. Admins are exempt. Someone over the limit sees: \"You've posted a lot in a short time. Please try again a little later.\""],
  open_after_install: ["Open the shared post after installing", "Someone on Android taps a shared Wano link without having the app: Google Play installs it and, on the first launch, the app opens that exact post (over the welcome screens) instead of a generic start. Needs app 2.3.59. iPhones can't pass this through the App Store, so they open as today."],
  share_play: ["Play button on shared videos", "When someone shares a Wano video on WhatsApp, iMessage, Facebook or X, the preview picture gets a ▶ in the middle, like TikTok and Instagram previews, so people see it's a video and tap. Videos only; photo posts unchanged. Previews already cached by WhatsApp keep their old picture."],
  upload_locked: ["Uploads need an account", "The upload address the video editor (Lambda) uses works without signing in, so anyone on the internet could store videos on our Cloudflare bill. On: without an account, only a running video-editor job gets an upload address (it asks under the job's own file name). Before turning on, open Failed uploads in Admin: \"Without an account: others\" should stay 0 for a few days while people use the video editor."],
  brand_links: ["Share links on wanoafrica.com", "Shared posts, profiles and Wano TV titles show wanoafrica.com instead of devbe.wanoafrica.com: the link previews and pages call themselves wanoafrica.com, and anyone opening an old devbe share link in a browser is sent to the same page on wanoafrica.com. Turn on after the website update is live. App 2.3.59 shares wanoafrica.com links itself."],
  comment_plus: ["Comments, new look", "In the app (2.3.59): anyone can open and read comments, signing in only to write, like or report; hearts on comments; a Creator label; \"...\" on a comment to report it with a reason or delete it (yours, or any on your own post), asking first; a comment that fails to send says so; teens 16-17 choose who can comment in Settings. Needs Comment safety on."],
  teen_comments: ["Teen comment safety", "On teen accounts' posts: under 16, only friends (people who follow each other) can comment, and it can't be opened up; 16 and 17, only people the teen follows unless they choose everyone (app 2.3.59). Comments with offensive words are held. A held comment is visible only to its writer. Every held comment and every switch change is kept in Safety record."],
  comment_guard: ["Comment safety", "Comments with links, from people going too fast (over 5 a minute, 20 on one post in an hour, 200 a day), or between people who blocked each other are kept visible only to the person who wrote them (old apps show no error, so nothing is refused). Comments from people you blocked are hidden. Signed-out viewers can read comments. Comment reports: three reports from accounts at least 3 days old hide a comment until you review it (Comment reports)."],
  quick_replies: ["Quick post replies and comments", "On voice notes and cards: type a private reply or tap a reaction without leaving, and it arrives in their messages with a small preview of what it answers. Posters can also turn on public comments for a card or voice note (off unless they choose it). Needs Quick posts on and app 2.3.58."],
  small_images: ["Small pictures", "The app loads small copies of pictures (avatars ~10 KB instead of up to 2 MB). Turn on once the Speed page shows the copies are done."],
  trial_posts: ["Trial posts", "Creators can post without telling followers, then share it later."],
  milestones: ["Creator milestones", "Celebrations at follower and view milestones, tier badges (Rising, Star, Gold, Legend) next to names, achievements page."],
  tv_play: ["Play Wano TV films", "Films play inside the app. Needs Wano TV series. Turn on only after testing a film on a phone."],
  safe_ban: ["Safe ban and remove", "Ban (including the team phone's Ban) suspends instead of wiping: the account is frozen and hidden, nothing is deleted, it can be undone for 10 minutes and every action needs a reason and goes in the Moderation log. Wiping is a separate owner step after 30 days. Works for every app version."],
  warnings: ["Warnings", "Staff can warn an account (warn, then limit, then suspend). The person sees it after the undo window, with what it was about, and can appeal once. Child-safety cases are never warned. Needs Safe ban; the in-app notice needs app 2.3.60, older apps get it from Wano Team."],
  staff_view: ["Staff see past blocks", "Staff accounts see comments from people who blocked them, and held or report-hidden ones, each labelled. Other people see nothing new."],
  staff_quiet: ["Staff activity counts nowhere", "Staff watching and liking never count as views, trending, challenge views or recommender signals (moderators watch reported videos)."],
  mod_tools: ["Moderation in the app", "Staff get Moderate, the reports inbox and the account card in the app, after a code from an authenticator app (set up on the Staff page). Needs Safe ban and app 2.3.60."],
  reserved_names: ["Reserved names", "Nobody but staff can sign up or rename to something that looks official (Wano Support, W4no Team, a check mark…). Real names like Wanojiru are fine. Existing accounts are untouched."],
  wano_team: ["Wano Team thread", "The official Wano Team thread: your updates (no pushes) and account notices (warnings) that can't be muted. Older apps get notices as a message from Wano Team; teens on older apps get a push that says nothing but 'You have a note from Wano'. Mark the account on the Staff page first."],
  whats_new_plus: ["What's new, visual", "Posters, stories, update notes, tips and event banners (app 2.3.60), audiences, and safe sending: staff first, then 1%, 10%, everyone. Older apps keep the plain card."],
  attention_cap: ["One attention limit", "What's new, the TV strip, flyers, quick-post rings and the review prompt share at most 3 a day per person (by their local day); the last one is kept for the first in your order. Safety notices are never limited. App 2.3.60."],
  challenge_plus: ["Challenges, visual", "A cover picture, entry grid, Join button, example video and Discover banner (app 2.3.60). Older apps keep the text version."],
  quick_launch: ["Quicker start", "App 2.3.61. A shorter intro animation; What's new, quick posts, milestones, notices and the birthday check appear a moment after the feed instead of with it; phones with about 3 GB of memory or less load one video ahead instead of two. Google Play showed 48% slow starts on 1.5-2 GB phones (21% of installs)."],
  push_ask: ["Ask for notifications at a good moment", "App 2.3.61. No more notification prompt 4 seconds after opening the app (22% of sessions said no). The app asks after someone follows a person, posts, or opens their notifications, with a short explanation first: at most 3 times, a week apart. Phones that already allow notifications keep working as before."],
  comeback: ["Comeback reminders", "App 2.3.61 tells the server once a day it was opened. People away 3-14 days get one push in their evening, at most once a week: a live challenge they haven't seen, or new posts from people they follow. Nothing to say, nothing sent. Never staff, never in quiet hours, counts toward the day's new-post limit. Older apps never get one."],
  wa_share: ["WhatsApp sharing", "App 2.3.62. The share button opens a short sheet with WhatsApp first (links carry ?s=wa); challenges get \"Invite on WhatsApp\". Counts shares to WhatsApp, share-page opens (a 1x1 picture browsers load, link previews don't; nothing personal kept) and Android installs from shared links. See the WhatsApp page. Turn on Open the shared post after installing too."],
  birthday_needed: ["Ask for a birthday (accounts without one)", "App 2.3.62. People with no birthday on their account are asked for it a few seconds after opening the app, at most once a day, never in an account's first 3 days. Friendly: \"Not now\" just closes, nothing is blocked. Also: a birthday already on an account can't be changed from the app any more; support changes it on the Moderation account card (Change birthday)."],
  birthday_required: ["Birthday required to post", "Only with Ask for a birthday on. \"Not now\" then works 3 times (on 3 different days); after that people need a birthday to post, comment and send messages (watching, liking and following still work). Older apps are never blocked. Leave off while growth comes first."],
  birthday_unknown_teen: ["Unknown age: teen comment rules", "Posts by people with no birthday get the 16-17 comment rules (only people they follow can comment, offensive words held) until they add one. Needs Teen comment safety on. Staff accounts are not affected. Turn on a week or two after Ask for a birthday."],
};

// Challenges, visual (challenge_plus): cover, example video, sound, Discover banner.
function challengeLook(c, main) {
  let cover = c.cover || null, coverSmall = c.cover_small || null;
  const file = el("input", { type: "file", accept: "image/jpeg,image/png,image/webp" });
  const preview = el("img", { style: "max-width: 200px; border-radius: 8px; display: " + (cover ? "block" : "none") + ";", src: safeUrl(coverSmall || cover) || "" });
  const alt = el("input", { type: "text", maxlength: 200, value: c.cover_alt || "", placeholder: "Describe the cover" });
  const example = el("input", { type: "text", maxlength: 40, value: c.example_video || "", placeholder: "Example post ID (its creator can't win)" });
  const sound = el("input", { type: "text", maxlength: 40, value: c.sound_id || "", placeholder: "Sound id from Wano's music (optional)" });
  const discover = el("input", { type: "checkbox" }); discover.checked = !!c.discover;
  const themes = el("input", { type: "text", maxlength: 200, value: (c.themes || []).join(", "), placeholder: "dance, culture (optional: what fits, for cards in the feeds)" });
  const funnel = el("div", { class: "small muted", text: "" });
  api("GET", `/challenges/${c.id}/card-funnel`).then((f) => {
    if (f) funnel.textContent = `Cards in the feeds: ${f.served} served · ${f.seen} seen · ${f.join_taps} tapped Join · ${f.posted} of them posted`;
  }).catch(() => {});
  file.addEventListener("change", async () => {
    const form = new FormData(); form.append("file", file.files[0]);
    try {
      const res = await fetch(API + "/admin/announcements/image", { method: "POST", headers: { Authorization: "Bearer " + token }, body: form });
      const d = await res.json().catch(() => null);
      if (!res.ok) throw new Error((d && d.detail) || "Upload failed");
      cover = d.image; coverSmall = d.image_small; preview.src = safeUrl(coverSmall) || ""; preview.style.display = "block"; toast("Cover ready");
    } catch (e) { toast(e.message, true); }
  });
  main.replaceChildren(...head("#" + c.hashtag + ": look", "Shown in app 2.3.60 with Challenges, visual on. Older apps keep the text version."),
    el("div", { class: "card" },
      el("label", { class: "field" }, el("span", { text: "Cover picture" }), file, preview),
      el("label", { class: "field" }, el("span", { text: "Cover description" }), alt),
      el("label", { class: "field" }, el("span", { text: "Example video" }), example),
      el("label", { class: "field" }, el("span", { text: "Sound" }), sound),
      el("label", { class: "field" }, el("span", { text: "Themes (words)" }), themes),
      el("label", { class: "row", style: "gap: 8px; margin: 8px 0;" }, discover, el("span", { text: "Banner on Discover" })),
      funnel,
      el("div", { class: "row", style: "gap: 8px;" },
        el("button", { class: "btn", text: "Save", onclick: async (e) => {
          const body = { cover, cover_small: coverSmall, alt: alt.value.trim() || null, example_video: example.value.trim() || null,
            sound_id: sound.value.trim() || null, discover: discover.checked,
            themes: themes.value.split(",").map((t) => t.trim().replace(/^#/, "").toLowerCase()).filter(Boolean).slice(0, 10) };
          if (await act(e.target, () => api("PUT", `/challenges/${c.id}/look`, body), "Saved")) RENDER.challenges(main);
        } }),
        el("button", { class: "btn secondary", text: "Back", onclick: () => RENDER.challenges(main) }))),
    sponsorCard(main, c));
}

// Sponsored challenge ("challenge_sponsor" switch): a brand paid Wano; the brand pays the prizes itself.
function sponsorCard(main, c) {
  const sp = c.sponsor || {};
  const f = {
    name: el("input", { type: "text", value: sp.name || "", maxlength: 60, placeholder: "Brand name" }),
    logo: el("input", { type: "text", value: sp.logo || "", maxlength: 1024, placeholder: "https://... (optional)" }),
    prize: el("input", { type: "text", value: sp.prize || "", maxlength: 140, placeholder: "Top 3 win UGX 200,000 airtime" }),
    terms: el("textarea", { maxlength: 600, rows: 3, placeholder: "Who pays the prizes, by when, and how to report a prize that wasn't paid" }),
    countries: el("input", { type: "text", value: (sp.countries || []).join(", "), placeholder: "UG, KE (empty = everywhere)" }),
    adults: el("input", { type: "checkbox" }),
  };
  f.terms.value = sp.terms || ""; f.adults.checked = !!sp.adults_only;
  return el("div", { class: "card", style: "margin-top: 14px;" },
    el("h3", { text: "Sponsor (paid by a brand)" }),
    el("p", { class: "sub", text: "Needs the Sponsored challenges switch. Never betting, loans, crypto or adult brands. The brand pays the winners directly." }),
    ...[["Brand", f.name], ["Logo link", f.logo], ["Prize", f.prize], ["Prize terms", f.terms], ["Countries", f.countries]].map(([t, i]) => el("label", { class: "field" }, el("span", { text: t }), i)),
    el("label", { class: "row", style: "gap: 8px; margin: 8px 0;" }, f.adults, el("span", { text: "Adults only (alcohol brands)" })),
    el("div", { class: "row", style: "gap: 8px;" },
      el("button", { class: "btn", text: "Save sponsor", onclick: async (e) => {
        const body = { name: f.name.value.trim(), logo: f.logo.value.trim() || null, prize: f.prize.value.trim(), terms: f.terms.value.trim(),
          countries: f.countries.value.split(",").map((x) => x.trim()).filter(Boolean), adults_only: f.adults.checked };
        if (await act(e.target, () => api("PUT", `/challenges/${c.id}/sponsor`, body), "Sponsor saved")) RENDER.challenges(main);
      } }),
      el("button", { class: "btn ghost-danger", text: "Remove sponsor", onclick: async (e) => {
        if (await act(e.target, () => api("DELETE", `/challenges/${c.id}/sponsor`), "Sponsor removed")) RENDER.challenges(main);
      } })));
}

const CHECKS = {
  age: (c) => "18 or older",
  phone: (c) => "Phone number on the account",
  account_days: (c) => `Account at least ${c.need} days old (${num(c.have)} days)`,
  followers: (c) => `${num(c.need)} followers (has ${num(c.have)})`,
  views_28d: (c) => `${num(c.need)} earning views in 28 days (has ${num(c.have)})`,
  viewers_28d: (c) => `${num(c.need)} different viewers in 28 days (has ${num(c.have)})`,
  no_copied_posts: (c) => c.have ? `No copied posts in 90 days (${c.have} marked)` : "No copied posts in 90 days",
};

const RENDER = {
  async overview(main) {
    const o = await api("GET", "/admin/overview");
    counts.payouts = o.payouts_waiting; counts.moderation = o.moderation_waiting; drawNav();
    const on = Object.entries(o.features).filter(([, v]) => v).map(([k]) => (FEATURES[k] || [k])[0]);
    const stat = (label, value, hint, page) => el("div", { class: "stat" + (page ? " link" : ""), onclick: page ? () => go(page) : null },
      el("div", { class: "label", text: label }), el("div", { class: "value", text: value }), el("div", { class: "hint", text: hint }));
    main.replaceChildren(...head("Overview", "What needs you today."),
      el("div", { class: "grid" },
        stat("Payouts to send", money(o.payouts_waiting_usd), `${o.payouts_waiting} waiting`, "payouts"),
        stat("Reported posts", num(o.moderation_waiting), "waiting for a decision", "moderation"),
        stat(`Cash pool ${o.pool.month}`, money(o.pool.pool_usd), `${num(o.pool.creators)} creators earning points`, "pool"),
        stat("Live challenges", num(o.challenges_live), "running now", "challenges")),
      el("div", { class: "card" }, el("div", { class: "row space" }, el("h3", { text: "Features turned on" }),
        el("button", { class: "btn secondary small", onclick: () => go("switches"), text: "Change" })),
        el("p", { class: on.length ? "" : "muted", text: on.length ? on.join(", ") : "Everything is off. The app looks the same as before." })));
  },

  async payouts(main, state) {
    state = state || "requested";
    const rows = await api("GET", "/admin/payouts?state=" + state);
    if (state === "requested") { counts.payouts = rows.length; drawNav(); }
    const tabs = el("div", { class: "tabs" }, ...[["requested", "Waiting"], ["approved", "Paid"], ["rejected", "Rejected"]].map(([s, l]) =>
      el("button", { class: s === state ? "on" : "", text: l, onclick: () => RENDER.payouts(main, s) })));
    const body = rows.length ? el("table", {},
      el("thead", {}, el("tr", {}, el("th", { text: "Creator" }), el("th", { text: "Amount" }), el("th", { text: "Send to" }),
        el("th", { text: state === "requested" ? "Asked" : "Decided" }), state === "requested" ? el("th", { text: "" }) : null)),
      el("tbody", {}, ...rows.map((p) => payoutRow(p, state, main)))) : el("div", { class: "empty", text: state === "requested" ? "No payouts waiting." : "Nothing here yet." });
    // momo_payouts: one CSV per mobile money network, for its bulk-payment page.
    const networks = state === "requested" ? [...new Set(rows.map((p) => (p.payout_account || {}).network).filter(Boolean))] : [];
    const batches = networks.length ? el("div", { class: "row", style: "gap: 8px; margin: 8px 0;" },
      el("span", { class: "small muted", text: "Download a batch:" }),
      ...networks.map((n) => el("button", { class: "btn secondary small", text: n, onclick: () => downloadBatch(rows, n) }))) : null;
    main.replaceChildren(...head("Payouts", "Send the money by mobile money, Pix or bank first, then press Mark as paid. Reject gives the cash back to the creator."), batches,
      tabs, el("div", { class: "card" }, body));
  },

  async pool(main, month) {
    month = month || lastMonth();
    const p = await api("GET", "/points/admin/pool/" + month);
    const open = p.state !== "distributed";
    const rev = el("input", { type: "number", min: 0, step: "0.01", value: p.revenue_usd || 0 });
    const pct = el("input", { type: "number", min: 0, max: 100, step: "0.1", value: p.percent });
    const floor = el("input", { type: "number", min: 0, step: "1", value: p.floor_usd });
    const pick = el("input", { type: "month", value: month, onchange: (e) => e.target.value && RENDER.pool(main, e.target.value) });
    const save = el("button", { class: "btn", text: "Save", onclick: async (e) => {
      const body = { revenue_usd: Number(rev.value), percent: Number(pct.value), floor_usd: Number(floor.value) };
      if ([body.revenue_usd, body.percent, body.floor_usd].some((v) => !isFinite(v) || v < 0)) return toast("Numbers can't be empty or negative", true);
      const send = async (confirm) => api("PUT", "/points/admin/pool/" + month, { ...body, confirm });
      const r = await act(e.target, async () => {
        try { return await send(false); }
        catch (err) {
          if (err.status === 400 && /confirm/i.test(err.message)) {
            const sure = await confirmBox("That's a big pool", err.message.replace(/ and send confirm: true if it's right\./, "."), "Yes, it's right");
            return sure ? await send(true) : undefined;
          }
          throw err;
        }
      });
      if (r) { toast("Saved"); RENDER.pool(main, month); }
    }});
    const share = el("button", { class: "btn danger", text: "Share out now", disabled: !open || !p.wano_creators, onclick: async (e) => {
      const ok = await confirmBox(`Share out ${month}?`,
        `${money(p.pool_usd)} goes to the top ${p.top_n} Wano Creators (${p.wano_creators} qualify). This can't be undone. If you do nothing it happens automatically on the 5th.`,
        "Share out", true);
      if (!ok) return;
      const r = await act(e.target, () => api("POST", `/points/admin/pool/${month}/distribute`));
      if (r) { toast(`Shared ${money(r.paid_usd)} with ${r.creators} creators`); RENDER.pool(main, month); }
    }});
    main.replaceChildren(...head("Cash pool", "Each month the pool is the bigger of the floor or your % of revenue. Only the top Wano Creators share it, $10 each on average."),
      el("div", { class: "row", style: "margin-bottom: 14px;" }, el("span", { class: "muted", text: "Month" }), el("div", { style: "width: 190px;" }, pick),
        el("span", { class: "pill " + (open ? "green" : "grey"), text: open ? "Open" : "Shared out" })),
      el("div", { class: "grid" },
        el("div", { class: "stat" }, el("div", { class: "label", text: "Pool" }), el("div", { class: "value", text: money(p.pool_usd) }),
          el("div", { class: "hint", text: `max(${money(p.floor_usd)}, ${p.percent}% of ${money(p.revenue_usd)})` })),
        el("div", { class: "stat" }, el("div", { class: "label", text: "Paid to" }), el("div", { class: "value", text: `top ${num(p.top_n)}` }),
          el("div", { class: "hint", text: `${num(p.wano_creators)} Wano Creators qualify` + (p.kept_usd ? ` · ${money(p.kept_usd)} stays with Wano ` +
            (p.wano_creators ? "(no one gets more than 25%)" : "(nobody qualifies)") : "") })),
        el("div", { class: "stat" }, el("div", { class: "label", text: "Points earned" }), el("div", { class: "value", text: num(p.total_points) }),
          el("div", { class: "hint", text: `${num(p.creators)} creators` }))),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "Revenue for " + month }),
          open ? null : el("div", { class: "warn", text: "This month is already shared out, so it can't change." }),
          el("label", { class: "field" }, el("span", { text: "Wano revenue that month (US$)" }), rev),
          el("label", { class: "field" }, el("span", { text: "% of revenue for creators" }), pct),
          el("label", { class: "field" }, el("span", { text: "Floor: the least you pay (US$)" }), floor),
          el("div", { class: "row" }, open ? save : null, open ? share : null)),
        el("div", { class: "card" }, el("h3", { text: open ? "Who would get paid now" : "Top shares" }),
          p.top.length ? el("table", {}, el("tbody", {}, ...p.top.map((t) => el("tr", {},
            el("td", {}, el("a", { href: "#creators", onclick: (ev) => { ev.preventDefault(); openCreator(t.user_id); }, text: t.username ? "@" + t.username : t.user_id })),
            el("td", { class: "muted", text: num(t.points) + " pts" }), el("td", { text: money(t.usd) })))))
            : el("div", { class: "empty", text: "Nobody qualifies yet." }))));
    [rev, pct, floor].forEach((i) => { i.disabled = !open; });
  },

  async creators(main, q) {
    const box = el("input", { type: "text", placeholder: "Username, user ID or a post link", value: q || "" });
    const out = el("div");
    const find = async () => {
      const v = box.value.trim();
      if (!v) return;
      out.replaceChildren(el("p", { class: "muted", text: "Looking…" }));
      try { out.replaceChildren(creatorCard(await api("GET", "/admin/creators/lookup?q=" + encodeURIComponent(v)), main, v)); }
      catch (e) { if (e.status !== 401) out.replaceChildren(el("div", { class: "card empty", text: e.message })); }
    };
    box.addEventListener("keydown", (e) => { if (e.key === "Enter") find(); });
    main.replaceChildren(...head("Creators", "Check whether someone is a Wano Creator, see their points and cash, and mark copied posts."),
      el("div", { class: "row", style: "margin-bottom: 14px; flex-wrap: nowrap;" }, box, el("button", { class: "btn", text: "Find", onclick: find })), out);
    if (q) find(); else box.focus();
  },

  async moderation(main) {
    const rows = await api("GET", "/reports/admin/queue?limit=100");
    counts.moderation = rows.length; drawNav();
    const avatarsCard = el("div", { class: "card", style: "display: none;" });
    main.replaceChildren(...head("Reported posts", "Held posts are hidden until you decide. Restore puts a post back; Remove deletes it."),
      el("div", { class: "card" }, rows.length ? el("table", {}, el("tbody", {}, ...rows.map((v) => {
        const thumb = safeUrl(v.thumbnail);
        const cats = Object.entries(v.categories || {}).map(([k, n]) => `${k.replace(/_/g, " ")} (${n})`).join(", ");
        return el("tr", {},
          el("td", { style: "width: 56px;" }, thumb ? el("img", { class: "thumb", src: thumb, alt: "", onerror: (e) => { e.target.style.visibility = "hidden"; } }) : el("div", { class: "thumb" })),
          el("td", {}, el("div", { text: v.title || "(no title)" }),
            el("div", { class: "small muted", text: `${v.reports} reports${cats ? ": " + cats : ""}` }),
            v.auto ? el("div", { class: "small", style: "margin-top: 2px;", text: `Nudity check: ${v.auto.verdict === "strong" ? "looks like nudity" : "possible nudity"}${v.held_by === "nudity_check" ? " (hidden by the checker)" : ""} · ${(v.auto.found || []).map((f) => f.term ? `words: "${f.term}"` : `${f.label.toLowerCase().replace(/_/g, " ")} ${Math.round(f.score * 100)}%`).join(", ")}` }) : null,
            el("div", { class: "row small", style: "margin-top: 4px;" },
              v.state === "held" ? el("span", { class: "pill amber", text: "Hidden" }) : el("span", { class: "pill grey", text: `${v.flags} flags` }),
              watchButton(v),
              el("a", { href: postLink(v.id), target: "_blank", rel: "noopener noreferrer", text: "Public page", title: "Hidden posts don't show on the public page" }),
              v.creator_id ? el("a", { href: "#creators", onclick: (e) => { e.preventDefault(); openCreator(v.creator_id); }, text: "Creator" }) : null)),
          el("td", { style: "text-align: right; white-space: nowrap;" },
            el("button", { class: "btn secondary small", text: "Restore", onclick: (e) => moderate(e.target, v, "restore", main) }), " ",
            el("button", { class: "btn ghost-danger small", text: "Remove", onclick: (e) => moderate(e.target, v, "remove", main) })));
      }))) : el("div", { class: "empty", text: "Nothing reported." })),
      avatarsCard);
    const n = await api("GET", "/admin/nudity-check").catch(() => null);
    if (!n || !n.avatars.length) return;
    const decideAvatar = async (btn, a, action) => {
      if (await act(btn, () => api("POST", `/admin/nudity-check/avatars/${encodeURIComponent(a.user_id)}`, { action }),
        action === "restore" ? "Restored" : "Kept hidden")) RENDER.moderation(main);
    };
    const what = (a) => a.kind === "bio" ? (a.hidden ? "Bio hidden" : "Bio still showing") :
      a.kind === "limit" ? "Posting paused 24 hours (repeat nudity)" : (a.hidden ? "Profile picture hidden (plain avatar shown)" : "Profile picture still showing");
    avatarsCard.replaceChildren(el("h3", { text: "Accounts flagged by the nudity check" }),
      el("table", {}, el("tbody", {}, ...n.avatars.map((a) => el("tr", {},
        el("td", {}, el("div", { text: what(a) }),
          el("div", { class: "small muted", text: `${a.verdict === "strong" ? "looks like porn or nudity" : "possible"} · ${(a.found || []).map((f) => f.term ? `"${f.term}"` : `${f.label.toLowerCase().replace(/_/g, " ")} ${Math.round(f.score * 100)}%`).join(", ")}` }),
          el("a", { href: "#creators", onclick: (e) => { e.preventDefault(); openCreator(a.user_id); }, text: "Open account" })),
        el("td", { style: "text-align: right; white-space: nowrap;" },
          el("button", { class: "btn secondary small", text: a.kind === "limit" ? "Lift pause" : "Restore", onclick: (e) => decideAvatar(e.target, a, "restore") }), " ",
          el("button", { class: "btn ghost-danger small", text: "Keep hidden", onclick: (e) => decideAvatar(e.target, a, "keep") })))))));
    avatarsCard.style.display = "";
  },

  async messagereports(main) {
    const r = await api("GET", "/admin/message-reports");
    counts.messagereports = r.items.length; drawNav();
    const decide = async (btn, rep, action) => {
      if (await act(btn, () => api("POST", `/admin/message-reports/${encodeURIComponent(rep.id)}`, { action }),
        action === "remove" ? "Message removed" : "Report dismissed")) RENDER.messagereports(main);
    };
    main.replaceChildren(...head("Reported messages", "Only the reported message and a few around it are shown, never the whole chat. Remove replaces it with \"Message removed by Wano\" for both people."),
      el("div", { class: "card" }, r.items.length ? el("table", {}, el("tbody", {}, ...r.items.map((rep) => el("tr", {},
        el("td", {},
          el("div", { class: "row small", style: "margin-bottom: 6px;" },
            el("span", { class: "pill amber", text: (rep.reason || "other").replace(/_/g, " ") }),
            el("span", { class: "muted", text: `@${(rep.sender && rep.sender.username) || "?"} reported by @${(rep.reporter && rep.reporter.username) || "?"}` })),
          ...(rep.context || []).map((m) => el("div", { class: "small", style: `padding: 3px 8px; border-radius: 6px; margin: 2px 0;${m.reported ? " background: #FFF4E5; font-weight: 600;" : ""}`,
            text: `@${m.from || "?"}: ${m.kind === "voice" ? "[voice message]" : m.kind === "post" && !m.text ? "[shared a post]" : (m.text || "[removed]")}${m.unsent ? "  (deleted by sender)" : ""}${(m.edits || []).length ? `  (edited; before: ${m.edits.map((t) => JSON.stringify(t)).join(", ")})` : ""}` },
              m.kind === "voice" && safeUrl(m.audio_url) ? el("audio", { controls: true, preload: "none", src: safeUrl(m.audio_url) }) : null,
              blurredMedia(m.media)))),
        el("td", { style: "text-align: right; white-space: nowrap; vertical-align: top;" },
          el("button", { class: "btn secondary small", text: "Dismiss", onclick: (e) => decide(e.target, rep, "dismiss") }), " ",
          el("button", { class: "btn ghost-danger small", text: "Remove", onclick: (e) => decide(e.target, rep, "remove") })))))) :
        el("div", { class: "empty", text: "No reported messages." })));
  },

  async hirejobs(main) {
    const [r, reels, rules] = await Promise.all([api("GET", "/hire/admin/jobs"), api("GET", "/hire/admin/reels"), api("GET", "/hire/admin/rules")]);
    counts.hirejobs = r.waiting + reels.reels.length; drawNav();
    const decide = async (btn, j, action) => {
      if (await act(btn, () => api("POST", `/hire/admin/jobs/${encodeURIComponent(j.id)}`, { action }),
        action === "remove" ? "Job removed" : "Job approved")) RENDER.hirejobs(main);
    };
    const pct = (x) => `${Math.round((x || 0) * 100)}%`;
    // Show reels: Wano watches the 3 videos against the five points. The signals only sort the list.
    const reelCard = (c) => {
      const boxes = reels.quality.map((q) => { const b = el("input", { type: "checkbox" }); b.dataset.key = q.key; return [b, q]; });
      const m = c.metrics;
      const decideReel = async (btn, action) => {
        const reasons = boxes.filter(([b]) => b.checked).map(([b]) => b.dataset.key);
        if (await act(btn, () => api("POST", `/hire/admin/reels/${encodeURIComponent(c.user_id)}`, { action, reasons }),
          action === "approve" ? "Hire-ready" : "Declined with reasons")) RENDER.hirejobs(main);
      };
      return el("div", { class: "card", style: "margin-bottom: 12px;" },
        el("div", { class: "row small", style: "margin-bottom: 8px; gap: 8px; flex-wrap: wrap;" },
          el("strong", { text: `@${c.username || "?"}` }), el("span", { class: "muted", text: c.display_name || "" }),
          el("span", { class: "muted", text: `${num(m.views_30)} real views (30 d) · ${pct(m.finish_rate)} watched to the end · ${num(m.videos)} videos · posted ${m.post_days_30} of 30 days · ${num(m.followers)} followers · ${m.shares_per_1k} shares and ${m.saves_per_1k} saves per 1,000 views` })),
        el("div", { class: "row", style: "gap: 10px; margin-bottom: 10px;" }, ...c.reel.map((v) => el("a", { href: `https://wanoafrica.com/v/${encodeURIComponent(v.id)}`, target: "_blank", rel: "noopener", title: v.caption || "Open the video" },
          safeUrl(v.thumbnail) ? el("img", { src: safeUrl(v.thumbnail), style: "width: 96px; height: 170px; object-fit: cover; border-radius: 8px; background: #111;" })
            : el("div", { style: "width: 96px; height: 170px; border-radius: 8px; background: #111;" })))),
        el("div", { class: "small muted", style: "margin-bottom: 6px;", text: "If you decline, tick what fell short:" }),
        el("div", { class: "row small", style: "gap: 14px; flex-wrap: wrap; margin-bottom: 10px;" }, ...boxes.map(([b, q]) => el("label", { title: q.tip }, b, " ", q.label))),
        el("div", { class: "row", style: "gap: 8px;" },
          el("button", { class: "btn small", text: "Approve: Hire-ready", onclick: (e) => decideReel(e.target, "approve") }),
          el("button", { class: "btn ghost-danger small", text: "Decline", onclick: (e) => decideReel(e.target, "decline") })));
    };
    // Rules: every number editable.
    const LABELS = { account_days: "Account age (days)", videos: "Public videos", post_days_30: "Days posted in the last 30", views_30: "Real views in 30 days",
      finish_rate: "Watched to the end (0-1, e.g. 0.25)", proven_post: "Needs a video pushed to more people", phone: "Needs a phone number",
      clean_days: "No warnings in the last (days)", category_posts: "Videos in their main category", pro_views_30: "Pro: real views in 30 days",
      pro_followers: "Pro: followers", pro_good_jobs: "Pro: jobs rated 👍" };
    const inputs = Object.entries(rules).filter(([k]) => k in LABELS).map(([k, v]) => {
      const i = typeof v === "boolean" ? el("input", { type: "checkbox" }) : el("input", { type: "number", step: k === "finish_rate" ? "0.01" : "1", min: "0", value: String(v), style: "width: 110px;" });
      if (typeof v === "boolean") i.checked = v;
      return [k, i, v];
    });
    const saveRules = async (btn) => {
      const body = {};
      for (const [k, i, v] of inputs) body[k] = typeof v === "boolean" ? i.checked : (k === "finish_rate" ? parseFloat(i.value) : parseInt(i.value, 10));
      if (await act(btn, () => api("PUT", "/hire/admin/rules", body), "Rules saved")) RENDER.hirejobs(main);
    };
    const readoutBox = el("div", { class: "small muted", text: "" });
    const countNow = async (btn) => {
      const o = await act(btn, () => api("GET", "/hire/admin/readout"));
      if (!o) return;
      const near = Object.entries(o.one_short || {}).map(([k, n]) => `${n} short only on ${LABELS[k] || k}`).join(" · ");
      readoutBox.textContent = `Of ${num(o.active_creators)} creators who posted in the last 30 days: ${num(o.meet_numbers)} meet the numbers, ${num(o.waiting)} waiting for review, ${num(o.hire_ready)} Hire-ready, ${num(o.pro)} Pro.${near ? " " + near + "." : ""}`;
    };
    main.replaceChildren(...head("Hire jobs", "Paid jobs businesses post for creators (the Hire a creator switch, app 2.3.82). Creators apply only once Wano has approved their show reel (Hire-ready); a job can be Pro only. Wano never handles the money."),
      el("h3", { text: `Show reels to watch (${reels.reels.length})` }),
      el("p", { class: "sub", text: "Watch the 3 videos. The five points: Original idea, The hook (first 2 seconds), Clear picture, Clean sound, Tells a story. Best signals first; the signals never decide." }),
      reels.reels.length ? el("div", {}, ...reels.reels.map(reelCard)) : el("div", { class: "card" }, el("div", { class: "empty", text: "No show reels waiting." })),
      el("h3", { text: "Jobs" }),
      el("div", { class: "card" }, r.jobs.length ? el("table", {}, el("tbody", {}, ...r.jobs.map((j) => el("tr", {},
        el("td", {},
          el("div", { class: "row small", style: "margin-bottom: 6px;" },
            el("span", { class: "pill " + (j.state === "review" ? "amber" : "grey"), text: ({ review: "Waiting", open: "Open", picked: "Creator picked", done: "Done", closed: "Closed" })[j.state] || j.state }),
            j.hidden ? el("span", { class: "pill amber", text: "Hidden" }) : null,
            el("span", { class: "muted", text: `@${j.by || "?"} · ${j.place || j.country || ""} · ${num(j.applicants)} applied · ${num(j.reports)} reports` })),
          el("div", { style: "font-weight: 600;", text: j.text }),
          el("div", { class: "muted small", text: `${num(j.pay)} ${j.currency}` })),
        el("td", { style: "text-align: right; white-space: nowrap; vertical-align: top;" },
          j.state === "review" || j.hidden ? el("button", { class: "btn secondary small", text: "Approve", onclick: (e) => decide(e.target, j, "approve") }) : null, " ",
          el("button", { class: "btn ghost-danger small", text: "Remove", onclick: (e) => decide(e.target, j, "remove") })))))) : el("div", { class: "empty", text: "No jobs yet." })),
      el("h3", { text: "Rules for Hire-ready and Pro" }),
      el("div", { class: "card" },
        el("table", {}, el("tbody", {}, ...inputs.map(([k, i]) => el("tr", {}, el("td", { text: LABELS[k] }), el("td", {}, i))))),
        el("div", { class: "row", style: "gap: 8px; margin-top: 10px;" },
          el("button", { class: "btn small", text: "Save rules", onclick: (e) => saveRules(e.target) }),
          el("button", { class: "btn secondary small", text: "How many creators qualify?", onclick: (e) => countNow(e.target) })),
        readoutBox));
  },

  async business(main) {
    const r = await api("GET", "/business/admin?state=waiting");
    const promos = r.promote.promos;
    const review = promos.filter((p) => p.state === "review"), claimed = promos.filter((p) => p.state === "claimed");
    const live = promos.filter((p) => ["live", "done", "ended"].includes(p.state));
    counts.business = r.accounts.length + review.length + claimed.length + r.orders.length; drawNav();
    const again = () => RENDER.business(main);
    const cat = (k) => r.categories[k] || k;
    const decideAcc = async (btn, a, action) => {
      const reason = action === "approve" ? "" : (prompt(action === "decline" ? "Why not? (they see this)" : "Why pause? (they see this)") || "");
      if (await act(btn, () => api("POST", `/business/admin/accounts/${encodeURIComponent(a.user_id)}`, { action, reason }), "Saved")) again();
    };
    const reasonSel = () => el("select", { style: "max-width: 200px;" }, ...Object.entries(r.promote.reasons).map(([k, v]) => el("option", { value: k, text: v })));
    const thumb = (p) => el("a", { href: `https://wanoafrica.com/v/${encodeURIComponent(p.video_id)}`, target: "_blank", rel: "noopener", title: "Open the post" },
      safeUrl(p.thumbnail) ? el("img", { src: safeUrl(p.thumbnail), style: "width: 64px; height: 114px; object-fit: cover; border-radius: 8px; background: #111;" })
        : el("div", { style: "width: 64px; height: 114px; border-radius: 8px; background: #111;" }));
    const money = (o) => o.price == null ? "Paid with credit" : `${num(o.price)} ${o.currency}`;
    // Prices: one row per country.
    const rows = Object.entries(r.prices).map(([cc, v]) => ({ cc, ...v }));
    const priceRow = (v) => {
      const f = {
        cc: el("input", { value: v.cc || "", maxlength: "2", style: "width: 46px;", placeholder: "UG" }),
        currency: el("input", { value: v.currency || "", maxlength: "4", style: "width: 60px;", placeholder: "UGX" }),
        packs: el("input", { value: (v.promote || []).map((p) => `${p.people}:${p.price}`).join(", "), style: "width: 230px;", placeholder: "1000:50000, 5000:200000" }),
        plan: el("input", { type: "number", min: "0", value: v.plan ? String(v.plan.price) : "", style: "width: 100px;", placeholder: "price" }),
        credit: el("input", { type: "number", min: "0", value: v.plan ? String(v.plan.credit) : "", style: "width: 90px;", placeholder: "people" }),
        pay_to: el("input", { value: v.pay_to || "", style: "width: 260px;", placeholder: "MTN MoMo merchant 123456 (wano app LLC)" }),
      };
      const tr = el("tr", {}, ...["cc", "currency", "packs", "plan", "credit", "pay_to"].map((k) => el("td", {}, f[k])));
      tr._f = f;
      return tr;
    };
    const tbody = el("tbody", {}, ...rows.map(priceRow));
    const savePrices = async (btn) => {
      const body = {};
      for (const tr of tbody.children) {
        const f = tr._f; const cc = f.cc.value.trim().toUpperCase();
        if (!cc) continue;
        const promote = f.packs.value.split(",").map((x) => x.trim()).filter(Boolean).map((x) => { const [a, b] = x.split(":"); return { people: parseInt(a, 10), price: parseInt(b, 10) }; });
        const plan = f.plan.value ? { price: parseInt(f.plan.value, 10), credit: parseInt(f.credit.value || "0", 10) } : null;
        body[cc] = { currency: f.currency.value.trim().toUpperCase(), pay_to: f.pay_to.value.trim(), promote, plan };
      }
      if (await act(btn, () => api("PUT", "/business/admin/prices", body), "Prices saved")) again();
    };
    main.replaceChildren(...head("Business & Promote", "Business accounts, Business plan payments and paid promotions. Phase 1: businesses pay the mobile money number under Prices and type the transaction ID; only confirm once you see the money arrive."),
      el("h3", { text: `Business accounts waiting (${r.accounts.length})` }),
      el("div", { class: "card" }, r.accounts.length ? el("table", {}, el("tbody", {}, ...r.accounts.map((a) => el("tr", {},
        el("td", {}, el("div", { style: "font-weight: 600;", text: `${a.name} · ${cat(a.category)}` }),
          el("div", { class: "muted small", text: `@${a.username || "?"} · ${a.city}, ${a.country} · joined ${String(a.joined || "").slice(0, 10)} · ${a.has_phone ? "has phone" : "no phone"}` })),
        el("td", { style: "text-align: right; white-space: nowrap;" },
          el("button", { class: "btn small", text: "Approve", onclick: (e) => decideAcc(e.target, a, "approve") }), " ",
          el("button", { class: "btn ghost-danger small", text: "Decline", onclick: (e) => decideAcc(e.target, a, "decline") })))))) : el("div", { class: "empty", text: "None waiting." })),
      el("h3", { text: `Payments to confirm (${claimed.length + r.orders.length})` }),
      el("p", { class: "sub", text: "Check the merchant account for each transaction ID first. \"Not found\" twice pauses the business." }),
      el("div", { class: "card" }, (claimed.length + r.orders.length) ? el("table", {}, el("tbody", {},
        ...r.orders.map((o) => el("tr", {}, el("td", { text: `Business plan · ${money(o)} · ID ${o.reference} · ${o.country || ""}` }),
          el("td", { style: "text-align: right; white-space: nowrap;" },
            el("button", { class: "btn small", text: "Money arrived", onclick: async (e) => { if (await act(e.target, () => api("POST", `/business/admin/orders/${o.id}`, { ok: true }), "Plan on")) again(); } }), " ",
            el("button", { class: "btn ghost-danger small", text: "Not found", onclick: async (e) => { if (await act(e.target, () => api("POST", `/business/admin/orders/${o.id}`, { ok: false }), "Marked not found")) again(); } })))),
        ...claimed.map((p) => el("tr", {}, el("td", { text: `Promote · ${p.business} · ${num(p.people)} people · ${money(p)} · ID ${p.reference}` }),
          el("td", { style: "text-align: right; white-space: nowrap;" },
            el("button", { class: "btn small", text: "Money arrived", onclick: async (e) => { if (await act(e.target, () => api("POST", `/business/admin/promos/${p.id}/payment`, { ok: true }), "Live")) again(); } }), " ",
            el("button", { class: "btn ghost-danger small", text: "Not found", onclick: async (e) => { if (await act(e.target, () => api("POST", `/business/admin/promos/${p.id}/payment`, { ok: false }), "Marked not found")) again(); } })))))) : el("div", { class: "empty", text: "Nothing to confirm." })),
      el("h3", { text: `Promotions to review (${review.length})` }),
      el("p", { class: "sub", text: "Watch the post. Refuse scams (asking for money or details), false claims, and anything outside the business's category." }),
      el("div", { class: "card" }, review.length ? el("table", {}, el("tbody", {}, ...review.map((p) => {
        const sel = reasonSel();
        return el("tr", {}, el("td", {}, thumb(p)),
          el("td", {}, el("div", { style: "font-weight: 600;", text: `${p.business} · ${cat(p.category)}` }),
            el("div", { class: "muted small", text: `@${p.username || "?"} · ${num(p.people)} people · ${p.city || p.country} · ${money(p)}` })),
          el("td", { style: "text-align: right; white-space: nowrap;" },
            el("button", { class: "btn small", text: "Approve", onclick: async (e) => { if (await act(e.target, () => api("POST", `/business/admin/promos/${p.id}/review`, { action: "approve" }), "Approved")) again(); } }), " ", sel, " ",
            el("button", { class: "btn ghost-danger small", text: "Reject", onclick: async (e) => { if (await act(e.target, () => api("POST", `/business/admin/promos/${p.id}/review`, { action: "reject", reason: sel.value }), "Rejected")) again(); } })));
      }))) : el("div", { class: "empty", text: "None waiting." })),
      el("h3", { text: "Running and finished (30 days)" }),
      el("div", { class: "card" }, live.length ? el("table", {}, el("tbody", {}, ...live.map((p) => el("tr", {}, el("td", {}, thumb(p)),
        el("td", {}, el("div", { style: "font-weight: 600;", text: `${p.business} · ${({ live: "Live", done: "Done", ended: "Ended" })[p.state]}` }),
          el("div", { class: "muted small", text: `${num(p.reached)} of ${num(p.people)} people · shown ${num((p.stats || {}).shown)} times · ${Math.round(((p.stats || {}).watch_rate || 0) * 100)}% watched · ${num((p.stats || {}).finished)} to the end` })),
        el("td", { style: "text-align: right;" }, p.state === "live" ? el("button", { class: "btn ghost-danger small", text: "Stop", onclick: async (e) => { if (confirm("Stop this promotion? What it didn't reach becomes their credit.") && await act(e.target, () => api("POST", `/business/admin/promos/${p.id}/stop`), "Stopped")) again(); } }) : null))))) : el("div", { class: "empty", text: "No promotions yet." })),
      el("h3", { text: "Prices per country" }),
      el("p", { class: "sub", text: "A country with no prices (or no \"how to pay\") sells nothing. Packages: people:price, comma separated. Plan: monthly price and the Promote credit (people) it includes." }),
      el("div", { class: "card" }, el("table", {}, el("thead", {}, el("tr", {}, ...["Country", "Currency", "Promote packages", "Plan price", "Plan credit", "How to pay"].map((t) => el("th", { text: t })))), tbody),
        el("div", { class: "row", style: "gap: 8px; margin-top: 10px;" },
          el("button", { class: "btn secondary small", text: "Add country", onclick: () => tbody.append(priceRow({})) }),
          el("button", { class: "btn small", text: "Save prices", onclick: (e) => savePrices(e.target) }))));
  },

  async bringin(main) {
    const r = await api("GET", "/bring-in/admin");
    const waiting = r.founding.filter((f) => f.state === "waiting"), approved = r.founding.filter((f) => f.state === "approved");
    const theirs = r.marks.filter((m) => m.state === "not_theirs"), own = r.marks.filter((m) => m.state === "own");
    counts.bringin = waiting.length + theirs.filter((m) => m.held).length; drawNav();
    const again = () => RENDER.bringin(main);
    const decide = async (btn, f, action) => {
      const reason = action === "approve" ? "" : (prompt("Why? (they see this)") || "");
      if (await act(btn, () => api("POST", `/bring-in/admin/founding/${encodeURIComponent(f.user_id)}`, { action, reason }), "Saved")) again();
    };
    const thumb = (m) => el("a", { href: `https://wanoafrica.com/v/${encodeURIComponent(m.video_id)}`, target: "_blank", rel: "noopener" },
      safeUrl(m.thumbnail) ? el("img", { src: safeUrl(m.thumbnail), style: "width: 64px; height: 114px; object-fit: cover; border-radius: 8px; background: #111;" })
        : el("div", { style: "width: 64px; height: 114px; border-radius: 8px; background: #111;" }));
    const elsewhere = (f) => (f.elsewhere || []).map((e) => `${e.app} @${e.name}${e.followers != null ? " · " + num(e.followers) + " followers" : ""}`).join(", ");
    const markRow = (m) => el("tr", {}, el("td", {}, thumb(m)),
      el("td", {}, el("div", { style: "font-weight: 600;", text: `@${m.username || "?"} · ${m.apps.join(", ")} logo · name on video: ${m.names.length ? "@" + m.names.join(", @") : "none readable"}` }),
        el("div", { class: "muted small", text: `Their names: ${m.their_handles.length ? "@" + m.their_handles.join(", @") : "none saved"}${m.held ? " · held (unhold in Reported posts if it's theirs)" : ""}` })),
      el("td", { style: "text-align: right;" }, el("button", { class: "btn secondary small", text: "It's theirs: full reach", onclick: async (e) => { if (await act(e.target, () => api("POST", `/bring-in/admin/marks/${m.video_id}/clear`), "Cleared")) again(); } })));
    main.replaceChildren(...head("Creators coming over", "Founding Creator applications, and videos the watermark check found with another app's logo."),
      el("h3", { text: `Founding Creators waiting (${waiting.length})` }),
      el("p", { class: "sub", text: `Open their channel first: their own work, real effort, nothing reposted. ${r.spots} spots per country; numbers are given in order.` }),
      el("div", { class: "card" }, waiting.length ? el("table", {}, el("tbody", {}, ...waiting.map((f) => el("tr", {},
        el("td", {}, el("div", { style: "font-weight: 600;", text: `@${f.username || "?"} · ${f.country}` }),
          el("div", { class: "muted small", text: `${num(f.followers)} Wano followers${elsewhere(f) ? " · " + elsewhere(f) : ""}` })),
        el("td", { style: "text-align: right; white-space: nowrap;" },
          el("button", { class: "btn small", text: "Approve", onclick: (e) => decide(e.target, f, "approve") }), " ",
          el("button", { class: "btn ghost-danger small", text: "Decline", onclick: (e) => decide(e.target, f, "decline") })))))) : el("div", { class: "empty", text: "None waiting." })),
      el("h3", { text: `Someone else's name on the video (${theirs.length})` }),
      el("div", { class: "card" }, theirs.length ? el("table", {}, el("tbody", {}, ...theirs.map(markRow))) : el("div", { class: "empty", text: "None." })),
      el("h3", { text: `Their own logo: followers only (${own.length})` }),
      el("div", { class: "card" }, own.length ? el("table", {}, el("tbody", {}, ...own.slice(0, 50).map(markRow))) : el("div", { class: "empty", text: "None." })),
      el("h3", { text: `Founding Creators (${approved.length})` }),
      el("div", { class: "card" }, approved.length ? el("table", {}, el("tbody", {}, ...approved.map((f) => el("tr", {},
        el("td", { text: `#${f.number} · ${f.country} · @${f.username || "?"}` }),
        el("td", { style: "text-align: right;" }, el("button", { class: "btn ghost-danger small", text: "Take back", onclick: (e) => decide(e.target, f, "revoke") })))))) : el("div", { class: "empty", text: "None yet." })));
  },

  async quickreports(main) {
    const r = await api("GET", "/admin/quick-reports");
    counts.quickreports = r.items.filter((q) => !q.deleted).length; drawNav();
    const decide = async (btn, q, action) => {
      if (await act(btn, () => api("POST", `/admin/quick-reports/${encodeURIComponent(q.id)}`, { action }),
        action === "remove" ? "Quick post removed" : "Quick post restored")) RENDER.quickreports(main);
    };
    main.replaceChildren(...head("Reported quick posts", "Voice notes and Status cards people reported. Three reports from established accounts hide one at once. Restore puts it back; Remove deletes it."),
      el("div", { class: "card" }, r.items.length ? el("table", {}, el("tbody", {}, ...r.items.map((q) => {
        const audio = q.kind === "voice" ? safeUrl(q.audio_url) : null;
        return el("tr", {},
          el("td", {},
            el("div", { class: "row small", style: "margin-bottom: 6px;" },
              el("span", { class: "pill amber", text: (q.reasons || []).join(", ").replace(/_/g, " ") || "other" }),
              q.deleted ? el("span", { class: "pill grey", text: "Removed" }) : q.hidden ? el("span", { class: "pill amber", text: "Hidden" }) : null,
              el("span", { class: "muted", text: `@${(q.owner && q.owner.username) || "?"} · ${q.reports} reports` })),
            q.kind === "card" ? el("div", { style: "font-weight: 600;", text: q.text || "[removed]" })
              : audio && !q.deleted ? el("audio", { controls: true, preload: "none", src: audio }) : el("div", { class: "muted", text: "[voice note removed]" })),
          el("td", { style: "text-align: right; white-space: nowrap; vertical-align: top;" },
            q.deleted ? null : el("button", { class: "btn secondary small", text: "Restore", onclick: (e) => decide(e.target, q, "restore") }), " ",
            q.deleted ? null : el("button", { class: "btn ghost-danger small", text: "Remove", onclick: (e) => decide(e.target, q, "remove") })));
      }))) : el("div", { class: "empty", text: "No reported quick posts." })));
  },

  async commentreports(main) {
    const r = await api("GET", "/admin/comment-reports");
    counts.commentreports = r.items.filter((c) => !c.deleted).length; drawNav();
    const decide = async (btn, c, action) => {
      if (await act(btn, () => api("POST", `/admin/comment-reports/${encodeURIComponent(c.comment_id)}`, { action }),
        action === "hide" ? "Comment hidden" : "Comment kept")) RENDER.commentreports(main);
    };
    main.replaceChildren(...head("Reported comments", "Comments people reported (needs the Comment safety switch and app 2.3.59). Three reports from accounts at least 3 days old hide one at once. Keep puts it back; Hide takes it down for everyone."),
      el("div", { class: "card" }, r.items.length ? el("table", {}, el("tbody", {}, ...r.items.map((c) => el("tr", {},
        el("td", {},
          el("div", { class: "row small", style: "margin-bottom: 6px;" },
            el("span", { class: "pill amber", text: String(c.reason || "other").replace(/_/g, " ") }),
            c.deleted ? el("span", { class: "pill grey", text: "Deleted" }) : c.hidden ? el("span", { class: "pill amber", text: "Hidden" }) : null,
            el("span", { class: "muted", text: `${c.reports} reports` })),
          el("div", { style: "font-weight: 600;", text: c.text || "[empty]" })),
        el("td", { style: "text-align: right; white-space: nowrap; vertical-align: top;" },
          c.deleted ? null : el("button", { class: "btn secondary small", text: "Keep", onclick: (e) => decide(e.target, c, "keep") }), " ",
          c.deleted ? null : el("button", { class: "btn ghost-danger small", text: "Hide", onclick: (e) => decide(e.target, c, "hide") })))))) : el("div", { class: "empty", text: "No reported comments." })));
  },

  async safety(main) {
    const r = await api("GET", "/admin/safety-record?days=90");
    const when = (d) => d ? new Date(d.endsWith && !d.endsWith("Z") ? d + "Z" : d).toLocaleString() : "";
    const dl = () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(r, null, 2)], { type: "application/json" }));
      a.download = `wano-safety-record-${new Date().toISOString().slice(0, 10)}.json`; a.click();
    };
    main.replaceChildren(...head("Safety record", "Wano's safety rules as written, when each was switched on or off and by whom, and what they held back in the last 90 days. Rules are never edited: a new wording is a new version."),
      el("div", { class: "row", style: "margin-bottom: 12px;" }, el("button", { class: "btn secondary small", text: "Download record (JSON)", onclick: dl })),
      el("div", { class: "card" }, el("h3", { text: "Rules" }), ...r.policies.map((p) => el("div", { style: "margin: 10px 0;" },
        el("div", { style: "font-weight: 600;", text: `${p.title} (${p.id})` }),
        el("div", { class: "small", text: p.text }),
        p.follows && p.follows.length ? el("div", { class: "small muted", text: "Follows: " + p.follows.join("; ") }) : null,
        el("div", { class: "small muted", text: `Recorded ${when(p.recorded_at)}${p.switch ? " · switch: " + p.switch : " · always on"}` })))),
      el("div", { class: "card" }, el("h3", { text: "Switch history" }), r.switch_history.length ? el("table", {}, el("tbody", {},
        ...r.switch_history.map((h) => el("tr", {}, el("td", { text: when(h.at) }), el("td", { text: h.switch }),
          el("td", { text: h.on ? "on" : "off" }), el("td", { class: "muted", text: h.by ? "@" + h.by : "" })))))
        : el("div", { class: "empty", text: "No switch changes yet." })),
      el("div", { class: "card" }, el("h3", { text: "Held comments (90 days)" }),
        el("div", { class: "small", text: Object.entries(r.held_comments).map(([k, n]) => `${k.replace(/_/g, " ")}: ${n}`).join(" · ") || "None" }),
        el("h3", { text: "Comment reports (90 days)" }),
        el("div", { class: "small", text: Object.entries(r.comment_reports).map(([k, n]) => `${k}: ${n}`).join(" · ") || "None" })));
  },

  async failedups(main) {
    const r = await api("GET", "/admin/failed-uploads");
    const attemptsCard = el("div", { class: "card" }, el("div", { class: "small muted", text: "Loading posting attempts..." }));
    const stat = (n, label) => el("div", { class: "card", style: "text-align:center; flex: 1 1 140px;" },
      el("div", { style: "font-size: 26px; font-weight: 700;", text: num(n) }), el("div", { class: "small muted", text: label }));
    const send = el("button", { class: "btn", text: `Send to ${num(r.to_invite)} creators`, disabled: !r.to_invite, onclick: async (e) => {
      if (!(await confirmBox("Send the invite?", `${num(r.to_invite)} creators (${num(r.reachable_by_push)} with notifications on) get this once:\n\n${r.title}\n${r.message}\n\nNobody is ever sent it twice.`, "Send"))) return;
      const out = await act(e.target, () => api("POST", "/admin/failed-uploads/invite", { confirm: true }), "Invites sent");
      if (out) RENDER.failedups(main);
    } });
    main.replaceChildren(...head("Failed uploads", `Creators whose video never finished uploading in the last ${r.days} days and who haven't posted since. The video can't be recovered (it never reached Cloudflare), but it's usually still in their gallery. Best sent once the app version that keeps trying broken uploads is in the store.`),
      el("div", { class: "row", style: "gap: 10px; flex-wrap: wrap;" },
        stat(r.failed_posts, "posts that never arrived"), stat(r.creators, "creators affected"),
        stat(r.posted_since, "posted again since"), stat(r.already_invited, "already invited"), stat(r.to_invite, "to invite now")),
      el("div", { class: "card" }, el("h3", { text: "The message (push notification, opens their profile)" }),
        el("div", { style: "font-weight: 600;", text: r.title }), el("div", { text: r.message }),
        el("div", { class: "small muted", style: "margin: 8px 0;", text: `${num(r.reachable_by_push)} of ${num(r.to_invite)} have notifications on; the others can't be reached this way.` }),
        send),
      attemptsCard);
    const a = await api("GET", "/admin/upload-attempts?days=7").catch(() => null);
    if (!a) return;
    const pct = (n) => (a.attempts ? ` (${Math.round(n / a.attempts * 100)}%)` : "");
    attemptsCard.replaceChildren(el("h3", { text: `Posting attempts, last ${a.days} days` }),
      el("p", { class: "small muted", text: "Each time the app gets an upload address, then whether a post followed. Counting started with this server update, so the first days are thin." }),
      el("table", {}, el("tbody", {},
        ...[["Upload addresses handed out", a.attempts, ""], ["Became a post", a.posted, pct(a.posted)],
          ["Refused by the server (see reasons)", a.refused, pct(a.refused)], ["Gave up, then posted from a later try", a.tried_again, pct(a.tried_again)],
          ["No post at all", a.no_post, pct(a.no_post)]].map(([k, v, p]) => el("tr", {}, el("td", { text: k }), el("td", { text: num(v) + p }))),
        ...Object.entries(a.by_platform).map(([k, v]) => el("tr", {}, el("td", { class: "muted", text: `${k}: posted` }), el("td", { text: `${num(v.posted)} of ${num(v.attempts)}` }))),
        el("tr", {}, el("td", { class: "muted", text: "Typical file size: posted / not posted" }), el("td", { text: `${a.size_mb.posted ?? "–"} MB / ${a.size_mb.not_posted ?? "–"} MB` })),
        ...(a.without_account ? [
          el("tr", {}, el("td", { text: "Without an account: video editor (joined videos, counted below, not above)" }), el("td", { text: num(a.without_account.video_editor) })),
          el("tr", {}, el("td", { text: "Without an account: others (must be 0 before \"Uploads need an account\" goes on)" }), el("td", { text: num(a.without_account.others) }))] : []),
        ...(a.joined_videos ? [el("tr", {}, el("td", { text: "Editor's joined videos that became posts" }),
          el("td", { text: `${num(a.joined_videos.became_posts)} of ${num(a.joined_videos.made)}` }))] : []))),
      el("h3", { text: `Why posts were refused (${num(a.refusals)})` }),
      a.refusal_reasons.length ? el("table", {}, el("tbody", {}, ...a.refusal_reasons.map((x) => el("tr", {}, el("td", { text: x.reason }), el("td", { text: num(x.count) })))))
        : el("div", { class: "empty", text: "None yet." }));
  },
  async political(main) {
    const r = await api("GET", "/admin/posts/political");
    const cards = r.items.map((p) => el("div", { class: "card" },
      el("div", { class: "row", style: "gap:12px;align-items:flex-start;" },
        p.image ? el("img", { src: p.image, alt: "", style: "width:64px;height:80px;object-fit:cover;border-radius:8px;" }) : el("span"),
        el("div", { style: "flex:1;min-width:0;" },
          el("div", { style: "font-weight:700;", text: p.title || "(no title)" }),
          el("div", { class: "small", style: "white-space:pre-wrap;", text: p.text }),
          el("div", { class: "small muted", text: `${new Date(p.created_at).toLocaleString()} · marked by ${p.by === "auto" ? "the check" : "an admin"} · post ${p.id}` })),
        el("button", { class: "btn secondary small", text: "Not political", onclick: async (e) => {
          const out = await act(e.target, () => api("POST", `/admin/posts/${p.id}/political`, { political: false }), "Back in discovery");
          if (out) e.target.closest(".card").remove();
        } }))));
    main.replaceChildren(...head("Political posts",
      "Posts the writing check read as political. They stay on the writer's profile and reach their followers, but stay out of For You, New (for people who don't follow the writer), Trending and first viewers. Politics is allowed, not promoted. Mark one Not political if the check got it wrong."),
      ...(r.on ? [] : [el("p", { class: "small muted", text: "The Posts: writing switch is off, so new posts aren't being checked yet." })]),
      ...(cards.length ? cards : [el("div", { class: "empty", text: "Nothing marked political." })]));
  },

  async paidcreators(main, month) {
    const r = await api("GET", "/admin/paid-creators" + (month ? "?month=" + encodeURIComponent(month) : ""));
    const d = r.defaults;
    const colour = { exceeded: "#1a7f37", done: "#1a7f37", on_track: "#1a7f37", spread: "#9a6700", behind: "#cf222e", quiet: "#cf222e", ended_short: "#cf222e" };
    const nInput = (v, min, max) => el("input", { type: "number", min, max, value: v, style: "width: 5em;" });
    // Month picker: this month and the 11 before it.
    const now = new Date();
    const pick = el("select", { onchange: () => RENDER.paidcreators(main, pick.value) },
      ...Array.from({ length: 12 }, (_, i) => {
        const x = new Date(now.getFullYear(), now.getMonth() - i, 1);
        const v = `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, "0")}`;
        return el("option", { value: v, text: x.toLocaleString(undefined, { month: "long", year: "numeric" }), selected: v === r.month });
      }));
    const bar = (p) => {
      const pct = Math.min(100, Math.round(p.counted / p.target * 100));
      return el("div", { style: "background:#eee;border-radius:6px;height:10px;width:160px;overflow:hidden;" },
        el("div", { style: `background:${colour[p.status] || "#888"};height:10px;width:${pct}%;` }));
    };
    const cal = (p) => {
      const [y, m] = p.month.split("-").map(Number);
      return el("div", { style: "display:flex;gap:2px;flex-wrap:wrap;max-width:330px;" },
        ...Array.from({ length: p.days_in_month }, (_, i) => {
          const key = `${p.month}-${String(i + 1).padStart(2, "0")}`;
          const n = p.per_day[key] || 0;
          const bg = n === 0 ? "#eee" : n > p.max_per_day ? "#d4a72c" : "#2da44e";
          return el("div", { title: `${new Date(y, m - 1, i + 1).toDateString()}: ${n} post${n === 1 ? "" : "s"}`,
            style: `width:9px;height:9px;border-radius:2px;background:${bg};` });
        }));
    };
    const editRow = (p) => {
      const t = nInput(p.target, 1, 500), mpd = nInput(p.max_per_day, 1, 50), md = nInput(p.min_days, 0, 31);
      const note = el("input", { type: "text", maxlength: 300, value: p.note, placeholder: "Note (deal, amount...)", style: "width: 16em;" });
      return el("div", { class: "row", style: "gap:8px;flex-wrap:wrap;align-items:center;margin-top:6px;" },
        el("span", { class: "small muted", text: "Target" }), t, el("span", { class: "small muted", text: "Count per day" }), mpd,
        el("span", { class: "small muted", text: "Min days" }), md, note,
        el("button", { class: "btn", text: "Save", onclick: async (e) => {
          const out = await act(e.target, () => api("PATCH", `/admin/paid-creators/${p.user_id}`,
            { target: +t.value, max_per_day: +mpd.value, min_days: +md.value, note: note.value }), "Saved");
          if (out) RENDER.paidcreators(main, month);
        } }),
        el("button", { class: "btn danger", text: "Remove from list", onclick: async (e) => {
          if (!(await confirmBox("Remove from the list?", `@${p.username} stops being counted and gets no more messages. You can add them back any time.`, "Remove", true))) return;
          const out = await act(e.target, () => api("DELETE", `/admin/paid-creators/${p.user_id}`), "Removed");
          if (out) RENDER.paidcreators(main, month);
        } }));
    };
    const rows = r.creators.map((p) => el("div", { class: "card" },
      el("div", { class: "row", style: "justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;" },
        el("div", {},
          el("a", { href: "#creators", onclick: (ev) => { ev.preventDefault(); openCreator(p.user_id); }, style: "font-weight:700;", text: p.display_name || p.username }),
          el("span", { class: "muted small", text: ` @${p.username}` }),
          p.can_notify ? null : el("span", { class: "small muted", text: " · notifications off" })),
        el("span", { style: `font-weight:700;color:${colour[p.status] || "#555"};`, text: p.status_text })),
      el("div", { class: "row", style: "gap:14px;align-items:center;flex-wrap:wrap;margin:8px 0;" },
        el("div", { style: "font-size:24px;font-weight:700;", text: `${p.counted} / ${p.target}` }), bar(p),
        el("div", { class: "small", text: `${p.days_posted} of ${p.min_days} days` + (p.posted > p.counted ? ` · ${p.posted} posted, ${p.posted - p.counted} over the ${p.max_per_day}-a-day limit` : "") }),
        el("div", { class: "small muted", text: p.finished ? "Month over" :
          `${p.days_left} days left · last post ${p.days_since_last === null ? "none yet" : p.days_since_last === 0 ? "today" : p.days_since_last === 1 ? "yesterday" : p.days_since_last + " days ago"}` })),
      cal(p),
      p.bunched_days.length ? el("div", { class: "small", style: "color:#9a6700;margin-top:4px;", text: `More than ${p.max_per_day} posts on: ${p.bunched_days.map((x) => +x.slice(8)).join(", ")}` }) : null,
      !p.finished && p.status !== "done" && p.status !== "exceeded" && p.max_possible < p.target
        ? el("div", { class: "small", style: "color:#cf222e;", text: `Can't reach ${p.target} this month any more (at most ${p.max_possible}).` }) : null,
      p.queued ? el("div", { class: "small", style: "color:#0969da;", text: `${p.queued} post${p.queued === 1 ? "" : "s"} queued to go out on the coming days (Spread out paid creators' posts).` }) : null,
      p.note ? el("div", { class: "small muted", text: p.note }) : null,
      p.finished ? null : editRow(p)));
    const who = el("input", { type: "search", maxlength: 200, placeholder: "Username, user ID or post link" });
    const t = nInput(d.target, 1, 500), mpd = nInput(d.max_per_day, 1, 50), md = nInput(d.min_days, 0, 31);
    const note = el("input", { type: "text", maxlength: 300, placeholder: "Note (deal, amount...)", style: "width: 16em;" });
    const add = el("div", { class: "card" }, el("h3", { text: "Add a creator" }),
      el("div", { class: "row", style: "gap:8px;flex-wrap:wrap;align-items:center;" }, who,
        el("span", { class: "small muted", text: "Target" }), t, el("span", { class: "small muted", text: "Count per day" }), mpd,
        el("span", { class: "small muted", text: "Min days" }), md, note,
        el("button", { class: "btn", text: "Add", onclick: async (e) => {
          if (!who.value.trim()) { toast("Type a username", true); return; }
          const out = await act(e.target, () => api("POST", "/admin/paid-creators",
            { user: who.value.trim(), target: +t.value, max_per_day: +mpd.value, min_days: +md.value, note: note.value }), "Added");
          if (out) RENDER.paidcreators(main, month);
        } })));
    main.replaceChildren(...head("Paid creators",
      `Creators Wano pays to post. Only ${d.max_per_day} posts a day count toward the target, and they must land on enough different days, so a pile on the last day doesn't count. Public posts that are still up. Green squares: days they posted; yellow: more than counts.`),
      el("div", { class: "row", style: "gap:10px;align-items:center;flex-wrap:wrap;" }, pick,
        el("span", { class: "small " + (r.switch_on ? "" : "muted"), text: r.switch_on ? "Reminders are on: creators get progress, nudges and applause; admins a Monday summary."
          : "Reminders are off (Feature switches > Paid creator reminders). This page works either way." })),
      ...(rows.length ? rows : [el("div", { class: "empty", text: "Nobody on the list yet." })]),
      add);
  },
  async places(main) {
    const q = el("input", { type: "search", maxlength: 60, placeholder: "Search: Ntinda, Kololo, Yaba..." });
    const cc = el("input", { type: "text", maxlength: 2, placeholder: "ug", style: "width: 4em;" });
    const box = el("div", {});
    const stats = await api("GET", "/admin/places/search?q=").catch(() => null);
    const draw = async () => {
      if (q.value.trim().length < 2) { box.replaceChildren(el("div", { class: "empty", text: "Type at least 2 letters." })); return; }
      const r = await api("GET", `/admin/places/search?q=${encodeURIComponent(q.value.trim())}${cc.value.trim() ? "&country=" + encodeURIComponent(cc.value.trim().toLowerCase()) : ""}`);
      box.replaceChildren(r.items.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Place", "Kind", "", ""].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...r.items.map((p) => el("tr", {},
          el("td", {}, el("div", { style: "font-weight: 600;", text: p.label }), p.hidden ? el("span", { class: "pill grey", text: "Hidden" }) : null),
          el("td", { text: p.kind }),
          el("td", {}, el("button", { class: "btn small secondary", text: "Rename", onclick: async (e) => {
            const name = prompt("New name for " + p.name, p.name);
            if (name && name.trim() && name.trim() !== p.name && await act(e.target, () => api("POST", `/admin/places/${encodeURIComponent(p.id)}`, { name: name.trim() }), "Renamed")) draw();
          } })),
          el("td", {}, el("button", { class: "btn small secondary", text: p.hidden ? "Show" : "Hide", onclick: async (e) => {
            if (await act(e.target, () => api("POST", `/admin/places/${encodeURIComponent(p.id)}`, { hidden: !p.hidden }), p.hidden ? "Shown" : "Hidden")) draw();
          } }))))))
        : el("div", { class: "empty", text: "Nothing found." }));
    };
    let t = null;
    q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(draw, 250); });
    cc.addEventListener("input", () => { clearTimeout(t); t = setTimeout(draw, 250); });
    main.replaceChildren(...head("Places", "The towns and neighbourhoods people can search and pick as their area (behind the Places switch). Hide a wrong or duplicate place, or fix its spelling; Home Ground cities and battles are separate and don't change."),
      el("div", { class: "card" },
        el("div", { class: "row", style: "gap: 8px;" }, q, cc, el("span", { class: "small muted", text: "country code (optional)" })),
        stats ? el("div", { class: "small muted", style: "margin: 6px 0;", text: `${num(stats.places)} places: ${num(stats.by_kind.city || 0)} cities, ${num(stats.by_kind.town || 0)} towns, ${num(stats.by_kind.area || 0)} neighbourhoods.` }) : null,
        box,
        el("div", { class: "small muted", style: "margin-top: 10px;", text: "Place names: © OpenStreetMap contributors, and GeoNames (CC BY 4.0)." })));
    draw();
  },
  async flyers(main) {
    const [r, opt] = await Promise.all([api("GET", "/admin/flyers"), api("GET", "/admin/flyers/options")]);
    const local = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const now = new Date();
    let editing = null;
    let image = null;
    let uploadRevision = 0, motionRevision = 0;
    let motion = null, picturePending = false, motionPending = false;
    const motionInput = el("input", { type: "file", accept: "video/mp4" });
    const motionPreview = el("img", { alt: "Motion strip preview", style: "display:none;width:100%;max-width:300px;" });
    const refreshSave = () => { save.disabled = picturePending || motionPending || !image; };
    const showMotion = () => {
      motionPreview.style.display = motion ? "block" : "none";
      if (motion) motionPreview.src = motion;
      else motionPreview.removeAttribute("src");
    };
    const clearMotion = () => {
      ++motionRevision;
      motion = null; motionPending = false; motionInput.value = "";
      showMotion(); refreshSave();
    };
    motionInput.addEventListener("change", async () => {
      const file = motionInput.files[0];
      if (!file) return;
      const revision = ++motionRevision;
      motionPending = true; refreshSave();
      const form = new FormData(); form.append("file", file);
      try {
        const res = await fetch(API + "/admin/flyers/motion", { method: "POST", headers: { Authorization: "Bearer " + token }, body: form });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Motion upload failed");
        if (revision !== motionRevision) return;
        motion = data.motion; showMotion(); toast("Motion strip ready");
      } catch (e) { if (revision === motionRevision) toast(e.message, true); }
      finally { if (revision === motionRevision) { motionPending = false; refreshSave(); } }
    });
    const f = {
      business: el("input", { type: "text", maxlength: 40, placeholder: "Mama Rose Kitchen" }),
      line: el("input", { type: "text", maxlength: 80, placeholder: "Lunch from 10,000 UGX, Kampala Road" }),
      category: el("select", {}, ...opt.categories.map((c) => el("option", { value: c.id, text: c.name + (c.adults_only ? " · 18+ with known birthday" : "") }))),
      countries: el("select", { multiple: true, size: 6 }, ...opt.countries.map((c) => el("option", { value: c.id, text: c.name }))),
      cities: el("select", { multiple: true, size: 6 }),
      button: el("select", {}, el("option", { value: "whatsapp", text: "WhatsApp" }), el("option", { value: "call", text: "Call" }),
        el("option", { value: "link", text: "Visit (website)" })),
      button_value: el("input", { type: "text", maxlength: 500, placeholder: "+256772123456" }),
      starts: el("input", { type: "datetime-local", value: local(now) }),
      ends: el("input", { type: "datetime-local", value: local(new Date(now.getTime() + 14 * 864e5)) }),
      cap: el("input", { type: "number", min: 1, placeholder: "No limit" }),
      testers: el("input", { type: "text", maxlength: 400, placeholder: "eilmer, nasir" }),
      topics: el("select", {multiple: true, size: 5}, ...(opt.clip_topics || []).map(t => el("option", {value:t.id, text:t.name}))),
      allViewers: el("input", { type: "checkbox" }),
      testersOnly: el("input", { type: "checkbox" }),
      priority: el("input", { type: "checkbox" }),
      slots: el("input", { type: "text", placeholder: "e.g. 1, 3" }),
      file: el("input", { type: "file", accept: "image/jpeg,image/png,image/webp" }),
      active: el("input", { type: "checkbox", checked: true }),
      circleQ: el("input", { type: "search", maxlength: 60, placeholder: "Type a place: Ntinda" }),
      circlePick: el("select", {}, el("option", { value: "", text: "No circle (whole cities or countries)" })),
      circleKm: el("select", {}, ...[["0.5", "500 m"], ["1", "1 km"], ["3", "3 km"], ["10", "10 km"]].map(([v, t]) => el("option", { value: v, text: t, selected: v === "1" }))),
    };
    const reachLine = el("div", { class: "small muted", text: "" });
    let circleLabel = {};
    const showReach = async () => {
      const pid = f.circlePick.value;
      if (!pid) { reachLine.textContent = ""; return; }
      try {
        const r = await api("GET", `/admin/places/reach?place_id=${encodeURIComponent(pid)}&km=${encodeURIComponent(f.circleKm.value)}`);
        reachLine.textContent = `Reaches ${r.label} adults who picked an area inside (${r.places_inside} places in the circle).`;
      } catch (e) { reachLine.textContent = ""; }
    };
    let circleTimer = null;
    f.circleQ.addEventListener("input", () => {
      clearTimeout(circleTimer);
      circleTimer = setTimeout(async () => {
        const q = f.circleQ.value.trim();
        if (q.length < 2) return;
        const cc = picked(f.countries)[0] || "";
        const r = await api("GET", `/admin/places/search?q=${encodeURIComponent(q)}${cc ? "&country=" + cc : ""}`).catch(() => ({ items: [] }));
        const keep = f.circlePick.value;
        f.circlePick.replaceChildren(el("option", { value: "", text: "No circle (whole cities or countries)" }),
          ...r.items.filter((p) => !p.hidden).map((p) => { circleLabel[p.id] = p.label; return el("option", { value: p.id, text: p.label, selected: p.id === keep }); }));
      }, 250);
    });
    f.circlePick.addEventListener("change", showReach);
    f.circleKm.addEventListener("change", showReach);
    const preview = el("img", { style: "max-width: 160px; max-height: 120px; border-radius: 8px; display: none; margin-top: 6px;", alt: "" });
    const picked = (sel) => [...sel.selectedOptions].map((o) => o.value);
    const fillCities = (keep) => {
      const cs = picked(f.countries);
      f.cities.replaceChildren(...opt.cities.filter((c) => cs.includes(c.country))
        .map((c) => el("option", { value: c.id, text: c.name, selected: (keep || []).includes(c.id) })));
    };
    f.countries.addEventListener("change", () => fillCities(picked(f.cities)));
    f.button.addEventListener("change", () => { f.button_value.placeholder = f.button.value === "link" ? "https://..." : "+256772123456"; });
    f.file.addEventListener("change", async () => {
      const file = f.file.files && f.file.files[0];
      if (!file) return;
      const revision = ++uploadRevision;
      image = null;
      preview.style.display = "none";
      picturePending = true; refreshSave();
      const form = new FormData();
      form.append("file", file);
      try {
        const res = await fetch(API + "/admin/flyers/image", { method: "POST", headers: { Authorization: "Bearer " + token }, body: form });
        const data = await res.json().catch(() => null);
        if (!res.ok) throw new Error((data && data.detail) || "Upload failed");
        if (revision !== uploadRevision) return;
        image = data;
        preview.src = safeUrl(data.image_small) || "";
        preview.style.display = "block";
        toast("Picture ready");
      } catch (e) { if (revision === uploadRevision) toast(e.message, true); }
      finally { if (revision === uploadRevision) { picturePending = false; refreshSave(); } }
    });
    const fill = (x) => {
      ++uploadRevision; ++motionRevision;
      picturePending = motionPending = false; motionInput.value = ""; motion = x?.motion || null; showMotion();
      f.file.value = "";
      save.disabled = false;
      editing = x ? x.id : null;
      image = x ? { image: x.image, image_small: x.image_small } : null;
      f.business.value = x ? x.business : ""; f.line.value = x ? x.line || "" : "";
      f.category.value = x ? x.category : "food"; f.button.value = x ? x.button : "whatsapp";
      f.button_value.value = x ? x.button_value : "";
      [...f.countries.options].forEach((o) => { o.selected = !!x && x.countries.includes(o.value); });
      fillCities(x ? x.cities : []);
      f.starts.value = x ? local(new Date(x.starts_at + "Z")) : local(new Date());
      f.ends.value = x ? local(new Date(x.ends_at + "Z")) : local(new Date(Date.now() + 14 * 864e5));
      f.cap.value = x && x.daily_cap ? x.daily_cap : "";
      f.testers.value = x && x.testers ? x.testers.join(", ") : "";
      [...f.topics.options].forEach(o => { o.selected = (x?.clip_topics || []).includes(o.value); });
      f.allViewers.checked = !!x?.all_viewers;
      f.testersOnly.checked = !!(x && x.testers_only);
      f.priority.checked = !!(x && x.priority);
      f.slots.value = x && x.slots && x.slots.length ? x.slots.join(", ") : "";
      f.active.checked = x ? x.active : true;
      const c = x && x.circle;
      f.circleQ.value = "";
      f.circlePick.replaceChildren(el("option", { value: "", text: "No circle (whole cities or countries)" }),
        ...(c ? [el("option", { value: c.place_id, text: c.label, selected: true })] : []));
      if (c) { circleLabel[c.place_id] = c.label; f.circleKm.value = String(c.km); }
      showReach();
      preview.src = image ? (safeUrl(image.image_small) || safeUrl(image.image) || "") : "";
      preview.style.display = image ? "block" : "none";
      save.textContent = x ? "Save changes" : "Create flyer";
    };
    const save = el("button", { class: "btn", text: "Create flyer", onclick: async (e) => {
      if (picturePending || motionPending) return;
      const s = new Date(f.starts.value), en = new Date(f.ends.value);
      if (isNaN(s) || isNaN(en)) return toast("Pick a start and end", true);
      if (!image) return toast("Upload the flyer picture first", true);
      const body = { business: f.business.value.trim(), line: f.line.value.trim(), category: f.category.value,
        countries: picked(f.countries), cities: picked(f.cities), motion, image: image.image, image_small: image.image_small || null,
        button: f.button.value, button_value: f.button_value.value.trim(), starts_at: s.toISOString(), ends_at: en.toISOString(),
        daily_cap: f.cap.value ? Number(f.cap.value) : null, active: f.active.checked,
        testers: f.testers.value.split(/[\s,]+/).map((t) => t.replace(/^@/, "").trim()).filter(Boolean),
        testers_only: f.testersOnly.checked, priority: f.priority.checked,
        slots: f.slots.value.split(/[ ,]+/).filter(Boolean).map(Number), all_viewers: f.allViewers.checked, clip_topics: picked(f.topics),
        circle: f.circlePick.value ? { place_id: f.circlePick.value, km: Number(f.circleKm.value) } : null };
      const circleWhere = body.circle ? ` within ${f.circleKm.selectedOptions[0].text} of ${circleLabel[body.circle.place_id] || body.circle.place_id}` : "";
      const where = body.testers_only ? `only the testers: ${body.testers.join(", ")}` : body.cities.length ? body.cities.map((c) => (opt.cities.find((x) => x.id === c) || { name: c }).name).join(", ")
        : body.countries.map((c) => (opt.countries.find((x) => x.id === c) || { name: c }).name).join(", ") + (circleWhere ? "" : " (whole country)");
      const whereAll = body.all_viewers ? "All viewers, including guests and all ages" : body.testers_only ? where : where + circleWhere;
      if (body.active && !(await confirmBox(editing ? "Save this flyer?" : "Start this flyer?",
        `${body.business}\nShown in: ${whereAll}\n${when(body.starts_at)} to ${when(body.ends_at)}\nOnly while the Local flyers switch is on.`, editing ? "Save" : "Start"))) return;
      const call = editing ? api("PUT", `/admin/flyers/${encodeURIComponent(editing)}`, body) : api("POST", "/admin/flyers", body);
      if (await act(e.target, () => call, editing ? "Saved" : "Flyer created")) RENDER.flyers(main);
    }});
    const pct = (x) => (x === null || x === undefined ? "–" : `${(x * 100).toFixed(1)}%`);
    const placeName = (id) => (opt.cities.find((c) => c.id === id) || opt.countries.find((c) => c.id === id) || { name: id }).name;
    const showReport = async (x) => {
      const rep = await act(null, () => api("GET", `/admin/flyers/${encodeURIComponent(x.id)}/report`));
      if (!rep) return;
      const t = (rows, key, label) => el("table", {}, el("thead", {}, el("tr", {}, ...[label, "Seen", "People", "Tapped", "Closed"].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...rows.map((d) => el("tr", {}, el("td", { text: key === "place" ? placeName(d.place) : d[key] }), el("td", { text: num(d.shown) }), el("td", { text: num(d.reach) }),
          el("td", { text: num(d.tap) }), el("td", { text: num(d.close) })))));
      const tot = rep.days.reduce((a, d) => ({ shown: a.shown + d.shown, reach: a.reach + d.reach, tap: a.tap + d.tap }), { shown: 0, reach: 0, tap: 0 });
      main.replaceChildren(...head(`${x.business}: last 30 days`, `Seen ${num(tot.shown)} times, ${num(tot.tap)} taps on ${x.button === "whatsapp" ? "WhatsApp" : x.button === "call" ? "Call" : "Visit"}. "People" counts each person once a day, so a regular viewer counts once for each day they saw it. Copy these numbers for the business.`),
        el("button", { class: "btn secondary", text: "Back to flyers", onclick: () => RENDER.flyers(main) }),
        el("div", { class: "two" }, el("div", { class: "card" }, el("h3", { text: "By place" }), rep.places.length ? t(rep.places, "place", "City / country") : el("div", { class: "empty", text: "Not shown yet." })),
          el("div", { class: "card" }, el("h3", { text: "By day" }), rep.days.length ? t(rep.days, "day", "Day") : el("div", { class: "empty", text: "Not shown yet." }))));
    };
    main.replaceChildren(...head("Local flyers", "Businesses' flyers in the Wano TV ticket's spot on shorts, marked Sponsored, with a WhatsApp, Call or Visit button. Standard flyers use the countries and cities you pick and exclude under-18s. All-viewer flyers also reach guests and all ages worldwide; drinks only to people whose birthday shows 18+. Turn on the Local flyers switch for any to show."),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "Make a flyer" }),
          el("label", { class: "field" }, el("span", { text: "Business name (40)" }), f.business),
          el("label", { class: "field" }, el("span", { text: "One line (80)" }), f.line),
          el("label", { class: "field" }, el("span", { text: "Picture (JPG, PNG or WebP, square or wide works best)" }), f.file, preview),
          el("label", { class: "field" }, el("span", { text: "Optional silent motion strip (MP4, first 10 seconds, 3:1 recommended)" }), motionInput, motionPreview),
          el("button", { class: "btn secondary", text: "Remove motion strip", onclick: clearMotion }),
          el("label", { class: "field" }, el("span", { text: "Advertiser category" }), f.category),
          el("label", { class: "field" }, el("span", { text: "Show on clips about (empty = all topics)" }), f.topics),
          el("label", { class: "row" }, f.allViewers, el("span", { text: "All viewers worldwide, including guests and under-18s" })),
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Countries (Ctrl/Cmd-click for more)" }), f.countries),
            el("label", { class: "field" }, el("span", { text: "Cities (none = whole country)" }), f.cities)),
          el("label", { class: "field" }, el("span", { text: "Circle round a place (optional, needs the Places switch): only people who picked an area inside" }), f.circleQ),
          el("div", { class: "two", style: "gap: 10px;" }, f.circlePick, f.circleKm),
          reachLine,
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Button" }), f.button),
            el("label", { class: "field" }, el("span", { text: "Number or link" }), f.button_value)),
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Starts" }), f.starts),
            el("label", { class: "field" }, el("span", { text: "Ends" }), f.ends)),
          el("label", { class: "field" }, el("span", { text: "Views per day (optional)" }), f.cap),
          el("label", { class: "field" }, el("span", { text: "Testers: usernames who see it anywhere, first (optional, up to 10)" }), f.testers),
          el("label", { class: "row", style: "gap: 8px; margin: 4px 0;" }, f.testersOnly, el("span", { text: "Testers only (a preview: nobody else sees it)" })),
          el("label", { class: "row", style: "gap: 8px; margin: 4px 0;" }, f.priority, el("span", { text: "Paid campaign: goes ahead of Wano TV (needs the 'Ad placement from Admin' switch; app 2.3.73)" })),
          el("label", {}, "Paid campaign: reserved posts in each session (optional, up to 5, at least 2 apart; 1 = the first post)", f.slots),
          el("label", { class: "row", style: "gap: 8px; margin: 8px 0;" }, f.active, el("span", { text: "On" })),
          el("div", { class: "row", style: "gap: 8px;" }, save, el("button", { class: "btn secondary", text: "Clear", onclick: () => fill(null) }))),
        el("div", { class: "card" }, el("h3", { text: "All flyers (last 30 days)" }), r.items.length ? el("table", {}, el("thead", {}, el("tr", {},
            ...["", "Seen", "People", "Tapped", "Tap rate", ""].map((h) => el("th", { text: h })))),
          el("tbody", {}, ...r.items.map((x) => el("tr", {},
            el("td", {}, el("div", { style: "font-weight: 600;", text: x.business }), el("div", { class: "small muted", text: x.line || "" }),
              el("div", { class: "row small", style: "margin-top: 4px; gap: 6px;" },
                el("span", { class: "pill " + (x.active ? "green" : "grey"), text: x.active ? "On" : "Off" }),
                x.testers_only ? el("span", { class: "pill", text: "Testers only" }) : null,
                x.priority ? el("span", { class: "pill", text: "Paid campaign" }) : null,
                el("span", { class: "muted", text: (x.all_viewers ? "All viewers worldwide" : (x.cities.length ? x.cities : x.countries).map(placeName).join(", ")) + (x.clip_topics?.length ? " · " + x.clip_topics.map(k => opt.clip_topics?.find(t => t.id === k)?.name || k).join(", ") : "") + (x.circle ? ` · ${x.circle.km} km round ${x.circle.label}` : "") + " · until " + when(x.ends_at) }))),
            el("td", { text: num(x.stats.shown) }), el("td", { text: num(x.stats.reach) }), el("td", { text: num(x.stats.tap) }),
            el("td", { text: pct(x.stats.tap_rate) }),
            el("td", { style: "text-align: right; white-space: nowrap;" },
              el("button", { class: "btn small secondary", text: "Numbers", onclick: () => showReport(x) }), " ",
              el("button", { class: "btn small secondary", text: "Edit", onclick: () => { fill(x); f.business.focus(); } }), " ",
              el("button", { class: "btn small secondary", text: x.active ? "Pause" : "Resume", onclick: async (e) => {
                if (await act(e.target, () => api("POST", `/admin/flyers/${encodeURIComponent(x.id)}/active`, { active: !x.active }), x.active ? "Paused" : "Resumed")) RENDER.flyers(main);
              } }))))))
          : el("div", { class: "empty", text: "No flyers yet." }))));
  },

  async whatsnew(main) {
    const winbackSendCard = () => {
      const box = el("div", { class: "small muted", text: "Loading…" });
      const STEP_TEXT = { 0: "Not started", 1: "1% of them", 10: "10% of them", 100: "Everyone" };
      const NEXT = { 0: 1, 1: 10, 10: 100 };
      const draw = (s) => {
        const part = (kind, label, x, what) => el("div", { style: "margin-bottom: 14px;" },
          el("div", { class: "row", style: "gap: 8px; align-items: center;" },
            el("b", { text: label }),
            el("span", { class: "pill " + (x.on ? "green" : "grey"), text: x.on ? "Switch on" : "Switch off" }),
            el("span", { class: "muted", text: STEP_TEXT[x.percent] })),
          el("div", { class: "small muted", text: what }),
          el("div", { class: "small", text: `Sent ${num(x.sent)} · failed ${num(x.failed)}` + (kind === "email" ? ` · unsubscribed ${num(x.unsubscribed)}` : "") + ` · came back after it ${num(x.came_back)}` }),
          NEXT[x.percent] !== undefined ? el("button", { class: "btn small secondary", style: "margin-top: 6px;",
            text: `Go to ${STEP_TEXT[NEXT[x.percent]].toLowerCase()}`, onclick: async (e) => {
              if (!confirm(`Send the win-back ${kind} to ${STEP_TEXT[NEXT[x.percent]].toLowerCase()}? This can't be undone for people who already got it.`)) return;
              if (await act(e.target, () => api("PUT", "/admin/winback/send/" + kind, { percent: NEXT[x.percent] }), "Step saved")) load();
            } }) : null);
        box.replaceChildren(
          part("email", "Email", s.email, `"${s.email.subject}" from The Wano Team, replies to ${s.email.reply_to}. Once per person ever, people away 2+ weeks.`),
          part("push", "Push", s.push, `"${s.push.title}: ${s.push.body}" Once per person ever, people away 15 days to 6 months.`),
          el("button", { class: "btn small secondary", text: "Send the email to me (test)", onclick: async (e) => {
            const r = await act(e.target, () => api("POST", "/admin/winback/test-email"), "Test sent");
            if (r && r.to) toast(r.sent ? `Sent to ${r.to}. Check it isn't in spam.` : `Didn't send to ${r.to}`, !r.sent);
          } }),
          el("div", { class: "small muted", style: "margin-top: 8px;", text: "Nothing goes out until its switch is on (Features) AND a step is chosen here. Turn them on only after 2.3.75 is public in both stores." }));
      };
      const load = async () => { try { draw(await api("GET", "/admin/winback/send")); } catch (err) { box.textContent = String(err.message || err); } };
      load();
      return el("div", { class: "card" }, el("h3", { text: "Win-back email and push" }), box);
    };
    const winbackCard = () => {
      const box = el("div", { class: "small muted", text: "Counts every account, so it takes a few seconds." });
      const GROUPS = [["here", "Here in the last 2 weeks"], ["away_2w_2m", "Away 2 weeks to 2 months"], ["away_2m_6m", "Away 2 to 6 months"],
        ["away_6m_1y", "Away 6 months to a year"], ["away_1y_plus", "Away over a year"], ["unknown", "Unknown (only watched on old apps)"]];
      const load = el("button", { class: "btn secondary", text: "Count them", onclick: async (e) => {
        e.target.disabled = true;
        try {
          const w = await api("GET", "/admin/winback");
          box.replaceChildren(el("table", {}, el("thead", {}, el("tr", {}, ...["", "People", "Have push", "Have email"].map((h) => el("th", { text: h })))),
            el("tbody", {}, ...GROUPS.map(([k, label]) => el("tr", {}, el("td", { text: label }),
              el("td", { text: num(w.groups[k].people) }), el("td", { text: num(w.groups[k].push) }), el("td", { text: num(w.groups[k].email) }))))),
            el("div", { class: "small muted", style: "margin-top: 6px;", text: `${num(w.total)} accounts. ${num(w.back_last_14_days)} came back after 30+ days in the last 2 weeks. ${w.note}` }));
        } catch (err) { box.textContent = String(err.message || err); }
        e.target.disabled = false;
      } });
      return el("div", { class: "card" }, el("h3", { text: "People who left" }),
        el("p", { class: "small muted", text: "Who was last here when, and how many we can still reach. Read only: nothing is sent from here." }), load, box);
    };
    const r = await api("GET", "/admin/announcements");
    const keys = Object.keys(FEATURES);
    let editing = null, image = null, current = null;
    const STYLE_TEXT = { card: "Card (every app)", poster: "Poster: big picture (2.3.60)", story: "Story: 2-4 pages on opening (2.3.60)",
      update_notes: "Update notes for one version (2.3.60)", tip: "Tip the first time someone reaches a feature (2.3.60)",
      banner: "Event banner until an end date (2.3.60)" };
    const f = {
      title: el("input", { type: "text", maxlength: 60, placeholder: "New: quick posts on your photo" }),
      body: el("textarea", { rows: 3, maxlength: 180, placeholder: "One or two short sentences." }),
      button: el("input", { type: "text", maxlength: 24, placeholder: "Make one (optional)" }),
      action: el("select", {}, ...r.actions.map((a) => el("option", { value: a, text: ACTION_TEXT[a] || a }))),
      target: el("input", { type: "text", maxlength: 24, placeholder: "Challenge id (for One challenge)" }),
      feature: el("select", {}, el("option", { value: "", text: "Always (no switch)" }),
        ...keys.map((k) => el("option", { value: k, text: (FEATURES[k] || [k])[0] }))),
      min_app: el("input", { type: "text", maxlength: 10, placeholder: "2.3.28" }),
      priority: el("input", { type: "number", min: 0, max: 100, value: 0 }),
      active: el("input", { type: "checkbox" }),
      style: el("select", {}, ...Object.entries(STYLE_TEXT).map(([k, v]) => el("option", { value: k, text: v }))),
      alt: el("input", { type: "text", maxlength: 200, placeholder: "Describe the picture for screen readers" }),
      ends: el("input", { type: "datetime-local" }),
      version: el("input", { type: "text", maxlength: 10, placeholder: "2.3.60 (update notes)" }),
      tip_key: el("input", { type: "text", maxlength: 40, placeholder: "reactions (tip: which feature)" }),
      who: el("select", {}, el("option", { value: "all", text: "Everyone" }), el("option", { value: "creators", text: "Creators (have posted)" }),
        el("option", { value: "viewers", text: "Viewers (never posted)" })),
      countries: el("input", { type: "text", maxlength: 120, placeholder: "ug, ke, ng (empty: all)" }),
      platform: el("select", {}, el("option", { value: "any", text: "Android and iPhone" }), el("option", { value: "android", text: "Android" }),
        el("option", { value: "ios", text: "iPhone" })),
      adults: el("input", { type: "checkbox" }),
      returners: el("input", { type: "checkbox" }),
      no_birthday: el("input", { type: "checkbox" }),
      file: el("input", { type: "file", accept: "image/jpeg,image/png,image/webp" }),
    };
    const preview = el("img", { style: "display:none; max-width: 180px; border-radius: 8px; margin-top: 6px;" });
    const pagesBox = el("div", {});
    const pages = [];
    const pageRow = (p) => {
      const t = el("input", { type: "text", maxlength: 60, placeholder: "Page title", value: (p && p.title) || "" });
      const b = el("input", { type: "text", maxlength: 180, placeholder: "Page text", value: (p && p.body) || "" });
      const a = el("input", { type: "text", maxlength: 200, placeholder: "Picture description", value: (p && p.alt) || "" });
      const up = el("input", { type: "file", accept: "image/jpeg,image/png,image/webp" });
      const row = { t, b, a, image: (p && p.image) || null };
      up.addEventListener("change", async () => { const d = await upload(up.files[0]); if (d) { row.image = d.image; toast("Page picture ready"); } });
      pages.push(row);
      pagesBox.append(el("div", { class: "card", style: "padding: 8px; margin: 6px 0;" }, t, b, a, up));
    };
    async function upload(file) {
      if (!file) return null;
      const form = new FormData(); form.append("file", file);
      try {
        const res = await fetch(API + "/admin/announcements/image", { method: "POST", headers: { Authorization: "Bearer " + token }, body: form });
        const data = await res.json().catch(() => null);
        if (!res.ok) throw new Error((data && data.detail) || "Upload failed");
        return data;
      } catch (e) { toast(e.message, true); return null; }
    }
    f.file.addEventListener("change", async () => {
      const d = await upload(f.file.files[0]);
      if (d) { image = d.image; preview.src = safeUrl(d.image_small) || ""; preview.style.display = "block"; toast("Picture ready"); }
    });
    const reachBox = el("div", { class: "small muted" });
    const REACH = ["team", 1, 10, 100];
    const reachText = (x) => (x === "team" ? "Staff only" : x + "% of people");
    const fill = (a) => {
      editing = a ? a.id : null; current = a;
      f.title.value = a ? a.title : ""; f.body.value = a ? a.body : ""; f.button.value = a ? a.button : "";
      f.action.value = a ? a.action : "none"; f.feature.value = a && a.feature ? a.feature : "";
      f.min_app.value = a && a.min_app ? a.min_app : ""; f.priority.value = a ? a.priority : 0; f.active.checked = !!(a && a.active);
      f.style.value = (a && a.style) || "card"; f.alt.value = (a && a.alt) || ""; f.version.value = (a && a.version) || "";
      f.tip_key.value = (a && a.tip_key) || ""; f.target.value = (a && a.target) || "";
      const aud = (a && a.audience) || {};
      f.who.value = aud.who || "all"; f.countries.value = (aud.countries || []).join(", "); f.platform.value = aud.platform || "any";
      f.adults.checked = aud.teens === false;
      f.returners.checked = aud.returners === true;
      f.no_birthday.checked = aud.no_birthday === true;
      f.ends.value = a && a.ends_at ? String(a.ends_at).slice(0, 16) : "";
      image = a ? a.image : null; preview.style.display = image ? "block" : "none"; preview.src = safeUrl(image) || "";
      pages.length = 0; pagesBox.replaceChildren();
      ((a && a.pages) || []).forEach(pageRow);
      const reach = a ? (a.reach === undefined ? 100 : a.reach) : null;
      reachBox.replaceChildren(a ? el("span", { text: "Now reaching: " + reachText(reach) }) : el("span", { text: "New items go to staff first (with What's new, visual on)." }),
        a && REACH.indexOf(reach) >= 0 && REACH.indexOf(reach) < 3 ? el("button", { class: "btn small", style: "margin-left: 8px;",
          text: "Next: " + reachText(REACH[REACH.indexOf(reach) + 1]),
          onclick: async (e) => { if (await act(e.target, () => api("PUT", `/admin/announcements/${encodeURIComponent(a.id)}`, { ...collect(), reach: REACH[REACH.indexOf(reach) + 1] }), "Reach widened")) RENDER.whatsnew(main); } }) : null);
      save.textContent = a ? "Save changes" : "Add announcement";
    };
    const collect = () => ({ title: f.title.value.trim(), body: f.body.value.trim(), button: f.button.value.trim(), action: f.action.value,
      feature: f.feature.value || null, min_app: f.min_app.value.trim() || null, priority: Number(f.priority.value) || 0,
      active: f.active.checked, image: image || null, style: f.style.value, alt: f.alt.value.trim() || null,
      ends_at: f.ends.value ? new Date(f.ends.value).toISOString() : null, version: f.version.value.trim() || null,
      tip_key: f.tip_key.value.trim() || null, target: f.target.value.trim() || null,
      pages: f.style.value === "story" ? pages.map((p) => ({ title: p.t.value.trim(), body: p.b.value.trim(), alt: p.a.value.trim(), image: p.image })) : null,
      audience: { who: f.who.value, countries: f.countries.value.split(",").map((x) => x.trim()).filter(Boolean),
        platform: f.platform.value, teens: !f.adults.checked, returners: f.returners.checked, no_birthday: f.no_birthday.checked } });
    const save = el("button", { class: "btn", text: "Add announcement", onclick: async (e) => {
      const body = collect();
      if (body.active && !(await confirmBox("Send this out?", `"${body.title}"\nPeople see it the next time they open the app (one a day at most, once each)${body.feature ? ", while " + ((FEATURES[body.feature] || [body.feature])[0]) + " is on" : ""}. With What's new, visual on, it goes to staff first.`, "Send"))) return;
      const call = editing ? api("PUT", `/admin/announcements/${encodeURIComponent(editing)}`, body) : api("POST", "/admin/announcements", body);
      if (await act(e.target, () => call, editing ? "Saved" : "Added")) RENDER.whatsnew(main);
    }});
    const pct = (x) => (x === null || x === undefined ? "–" : `${Math.round(x * 100)}%`);
    main.replaceChildren(...head("What's new", "Short announcements in the app. One a day at most, each once per person, never to brand-new accounts, only while its switch is on and on apps new enough. Turn on the What's new switch for any of them to go out."),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "Write one" }),
          el("label", { class: "field" }, el("span", { text: "Look" }), f.style),
          el("label", { class: "field" }, el("span", { text: "Title (60)" }), f.title),
          el("label", { class: "field" }, el("span", { text: "Message (180)" }), f.body),
          el("label", { class: "field" }, el("span", { text: "Picture (shrunk to a few tens of KB)" }), f.file, preview),
          el("label", { class: "field" }, el("span", { text: "Picture description (needed for posters and stories)" }), f.alt),
          el("div", {}, el("div", { class: "small muted", text: "Story pages (2-4, for the Story look):" }), pagesBox,
            el("button", { class: "btn small secondary", text: "Add a page", onclick: () => { if (pages.length < 4) pageRow(null); } })),
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Button text" }), f.button),
            el("label", { class: "field" }, el("span", { text: "Button opens" }), f.action)),
          el("label", { class: "field" }, el("span", { text: "Challenge (for One challenge)" }), f.target),
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Only while this is on" }), f.feature),
            el("label", { class: "field" }, el("span", { text: "From app version" }), f.min_app)),
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Who" }), f.who),
            el("label", { class: "field" }, el("span", { text: "Phones" }), f.platform)),
          el("label", { class: "field" }, el("span", { text: "Countries" }), f.countries),
          el("label", { class: "row", style: "gap: 8px; margin: 4px 0;" }, f.adults, el("span", { text: "Adults only (never to under-18s)" })),
          el("label", { class: "row", style: "gap: 8px; margin: 4px 0;" }, f.returners, el("span", { text: "Only people coming back after 30+ days away (\"welcome back\")" })),
          el("label", { class: "row", style: "gap: 8px; margin: 4px 0;" }, f.no_birthday, el("span", { text: "Only people who haven't added a birthday (it disappears once they add one)" })),
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Ends (banners must)" }), f.ends),
            el("label", { class: "field" }, el("span", { text: "Update notes for version" }), f.version)),
          el("label", { class: "field" }, el("span", { text: "Tip: feature key" }), f.tip_key),
          el("label", { class: "field" }, el("span", { text: "Priority (higher goes first)" }), f.priority),
          el("label", { class: "row", style: "gap: 8px; margin: 8px 0;" }, f.active, el("span", { text: "On (sends it out)" })),
          reachBox,
          el("div", { class: "row", style: "gap: 8px; margin-top: 8px;" }, save,
            el("button", { class: "btn secondary", text: "Clear", onclick: () => fill(null) }),
            el("button", { class: "btn secondary", text: "Add Claude's 3 drafts", onclick: async (e) => {
              if (await act(e.target, () => api("POST", "/admin/announcements/suggested"), "Drafts added (all off)")) RENDER.whatsnew(main);
            } }))),
        el("div", { class: "card" }, el("h3", { text: "All announcements" }), r.items.length ? el("table", {}, el("thead", {}, el("tr", {},
            ...["", "Shown", "Tapped", "Closed", "Not now", "Tap rate", "Tried in 7 days", ""].map((h) => el("th", { text: h })))),
          el("tbody", {}, ...r.items.map((a) => el("tr", {},
            el("td", {}, el("div", { style: "font-weight: 600;", text: a.title }), el("div", { class: "small muted", text: a.body }),
              el("div", { class: "row small", style: "margin-top: 4px; gap: 6px;" },
                el("span", { class: "pill " + (a.active ? "green" : "grey"), text: a.active ? "On" : "Off" }),
                el("span", { class: "muted", text: STYLE_TEXT[a.style || "card"].split(" (")[0].split(":")[0] }),
                a.reach !== undefined && a.reach !== 100 ? el("span", { class: "pill grey", text: reachText(a.reach) }) : null,
                a.feature ? el("span", { class: "muted", text: "while " + ((FEATURES[a.feature] || [a.feature])[0]) }) : null,
                a.min_app ? el("span", { class: "muted", text: "app " + a.min_app + "+" }) : null)),
            el("td", { text: num(a.shown) }), el("td", { text: num(a.tap) }), el("td", { text: num(a.close) }),
            el("td", { text: num(a.not_now) }), el("td", { text: pct(a.tap_rate) }),
            el("td", { title: a.tried ? `${num(a.tried.tried_7d)} tried it within 7 days of seeing this; ${num(a.tried.already)} had used it before; ${num(a.tried.waiting)} still inside their 7 days` : "Counts Show me, Find friends, Groups and Post to Status when this is tied to that switch",
              text: a.tried ? `${pct(a.tried.rate)} (${num(a.tried.tried_7d)})` : "–" }),
            el("td", { style: "text-align: right;" }, el("button", { class: "btn small secondary", text: "Edit", onclick: () => { fill(a); f.title.focus(); } }))))))
          : el("div", { class: "empty", text: "None yet. \"Add Claude's 3 drafts\" gives you three to edit." }))),
      winbackCard(), winbackSendCard());
    fill(null);
  },

  async challenges(main) {
    const rows = await api("GET", "/admin/challenges");
    const now = new Date();
    const local = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const f = {
      hashtag: el("input", { type: "text", placeholder: "#danceug", maxlength: 41 }),
      title: el("input", { type: "text", placeholder: "Dance challenge", maxlength: 80 }),
      description: el("textarea", { rows: 2, maxlength: 500, placeholder: "What to post (optional)" }),
      starts: el("input", { type: "datetime-local", value: local(now) }),
      ends: el("input", { type: "datetime-local", value: local(new Date(now.getTime() + 7 * 864e5)) }),
      prize: el("input", { type: "number", min: 0, max: 100000, value: 0 }),
    };
    const create = el("button", { class: "btn", text: "Create challenge", onclick: async (e) => {
      const s = new Date(f.starts.value), en = new Date(f.ends.value);
      if (isNaN(s) || isNaN(en)) return toast("Pick a start and end", true);
      const body = { hashtag: f.hashtag.value.trim(), title: f.title.value.trim(), description: f.description.value.trim(),
        starts_at: s.toISOString(), ends_at: en.toISOString(), prize_points: Number(f.prize.value) || 0 };
      const ok = await confirmBox("Create this challenge?", `${body.title} (#${body.hashtag.replace(/^#/, "")})\n${when(body.starts_at)} to ${when(body.ends_at)}\nPeople see it in the app straight away once Challenges is switched on.`, "Create");
      if (!ok) return;
      if (await act(e.target, () => api("POST", "/challenges", body), "Challenge created")) RENDER.challenges(main);
    }});
    const pill = { live: "green", upcoming: "amber", ended: "grey" };
    main.replaceChildren(...head("Challenges", "Hashtag challenges, up to 14 days each. Posts with the hashtag join automatically."),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "New challenge" }),
          el("label", { class: "field" }, el("span", { text: "Hashtag" }), f.hashtag),
          el("label", { class: "field" }, el("span", { text: "Title" }), f.title),
          el("label", { class: "field" }, el("span", { text: "Description" }), f.description),
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Starts" }), f.starts),
            el("label", { class: "field" }, el("span", { text: "Ends" }), f.ends)),
          el("label", { class: "field" }, el("span", { text: "Prize points for the winner (optional)" }), f.prize), create),
        el("div", { class: "card" }, el("h3", { text: "All challenges" }), rows.length ? el("table", {}, el("tbody", {}, ...rows.map((c) => el("tr", {},
          el("td", {}, el("div", { style: "font-weight: 600;", text: "#" + c.hashtag }), el("div", { class: "small muted", text: c.title }),
            el("div", { class: "small muted", text: `${when(c.starts_at)} – ${when(c.ends_at)}` })),
          el("td", {}, el("span", { class: "pill " + pill[c.state], text: c.state })),
          el("td", { style: "text-align: right;" }, c.state !== "ended" ? el("button", { class: "btn ghost-danger small", text: "End now", onclick: async (e) => {
            if (!(await confirmBox(`End #${c.hashtag} now?`, "The leaderboard freezes as it is now.", "End now", true))) return;
            if (await act(e.target, () => api("POST", `/admin/challenges/${c.id}/end`), "Challenge ended")) RENDER.challenges(main);
          }}) : null, el("button", { class: "btn small secondary", style: "margin-left: 6px;", text: "Look", onclick: () => challengeLook(c, main) })))))) : el("div", { class: "empty", text: "No challenges yet." }))));
  },

  async stores(main) {
    const r = await api("GET", "/install-source/admin");
    const rows = (r && r.stores) || [];
    main.replaceChildren(...head("Installs by store", "Accounts by the store their app came from. Each app reports once after sign-in, so people who never sign in aren't counted here; Play Console and Palm Store's own console show raw downloads. Needs the switch Count installs by store."),
      el("div", { class: "card" }, el("table", {}, el("thead", {}, el("tr", {}, ...["Store", "Accounts", `New, last ${r.days || 7} days`, "Have posted"].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...rows.map((x) => el("tr", {}, el("td", { text: x.name }), el("td", { text: num(x.accounts) }),
          el("td", { text: num(x.new) }), el("td", { text: num(x.posted) })))))));
  },

  async feedcards(main) {
    // feed_cards (app 2.3.83): Wano TV / announcement / sponsor cards, and "How often" for all feed cards.
    const d = await api("GET", "/feed-cards/admin/all");
    const local = (x) => new Date(x.getTime() - x.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const now = new Date();
    const SCREEN_NAMES = { wano_tv: "Wano TV", discover: "Discover", challenges: "Challenges", trending: "Trending", hire: "Hire a creator",
      upload: "Post a video", no_data: "Watch without data", whats_new: "What's new", business: "Business accounts" };
    const KIND_NAMES = { tv: "Wano TV title", note: "Announcement from Wano", sponsor: "Sponsored" };
    const f = {
      kind: el("select", {}, ...d.kinds.map((k) => el("option", { value: k, text: KIND_NAMES[k] || k }))),
      title: el("input", { type: "text", maxlength: 60, placeholder: "Big title (2–60 characters)" }),
      body: el("textarea", { rows: 2, maxlength: 160, placeholder: "A line or two (optional, up to 160)" }),
      cta: el("input", { type: "text", maxlength: 24, placeholder: "Button, e.g. Watch now" }),
      image: el("input", { type: "text", maxlength: 1024, placeholder: "Picture link (or upload below)" }),
      file: el("input", { type: "file", accept: "image/*" }),
      ttype: el("select", {}, ...[["tv", "A Wano TV title"], ["challenge", "A challenge"], ["profile", "A creator (@username, 16+)"],
        ["screen", "A screen in Wano"], ["link", "A page on wanoafrica.com"]].map(([v, t]) => el("option", { value: v, text: t }))),
      tvalue: el("input", { type: "text", maxlength: 300, placeholder: "@username or https://wanoafrica.com/…" }),
      tvPick: el("select", { style: "display:none" }, ...(d.titles.length ? d.titles.map((t) => el("option", { value: t.id, text: `${t.title}${t.age_rating ? " (" + t.age_rating + ")" : ""}` }))
        : [el("option", { value: "", text: "No live Wano TV titles" })])),
      chPick: el("select", { style: "display:none" }, ...(d.challenges.length ? d.challenges.map((c) => el("option", { value: c.id, text: `#${c.hashtag} · ${c.title}` }))
        : [el("option", { value: "", text: "No live or coming challenges" })])),
      screen: el("select", { style: "display:none" }, ...d.screens.map((k) => el("option", { value: k, text: SCREEN_NAMES[k] || k }))),
      starts: el("input", { type: "datetime-local", value: local(now) }),
      ends: el("input", { type: "datetime-local", value: local(new Date(now.getTime() + 7 * 864e5)) }),
      countries: el("input", { type: "text", maxlength: 80, placeholder: "UG, KE (empty = everywhere)" }),
      adults: el("input", { type: "checkbox" }),
      sponsor: el("input", { type: "text", maxlength: 40, placeholder: "Brand name (sponsored cards)" }),
    };
    const sync = () => { const t = f.ttype.value; f.screen.style.display = t === "screen" ? "" : "none";
      f.tvPick.style.display = t === "tv" ? "" : "none"; f.chPick.style.display = t === "challenge" ? "" : "none";
      f.tvalue.style.display = t === "profile" || t === "link" ? "" : "none";
      f.sponsor.parentElement.style.display = f.kind.value === "sponsor" ? "" : "none";
      if (f.kind.value === "tv" && t !== "tv") { f.ttype.value = "tv"; return sync(); } f.ttype.disabled = f.kind.value === "tv"; };
    f.ttype.onchange = sync; f.kind.onchange = sync;
    f.file.onchange = async () => {
      const file = f.file.files[0]; if (!file) return;
      if (file.size > 20 * 1024 * 1024) return toast("The picture is over 20 MB", true);
      const fd = new FormData(); fd.append("photo", file);
      const out = await act(null, () => apiForm("/admin/studio/photo", fd), "Picture uploaded");
      if (out && out.url) f.image.value = out.url;
    };
    const create = el("button", { class: "btn", text: "Create card", onclick: async (e) => {
      const st = new Date(f.starts.value), en = new Date(f.ends.value);
      if (isNaN(st) || isNaN(en)) return toast("Pick a start and end", true);
      const tv = { screen: f.screen.value, tv: f.tvPick.value, challenge: f.chPick.value }[f.ttype.value] ?? f.tvalue.value.trim();
      if (!tv) return toast("Pick where the button goes", true);
      const body = { kind: f.kind.value, title: f.title.value.trim(), body: f.body.value.trim(), cta: f.cta.value.trim(),
        image: f.image.value.trim() || null, target: { type: f.ttype.value, value: tv }, starts_at: st.toISOString(), ends_at: en.toISOString(),
        countries: f.countries.value.split(/[ ,]+/).map((x) => x.trim()).filter(Boolean), adults_only: f.adults.checked,
        sponsor: f.kind.value === "sponsor" ? { name: f.sponsor.value.trim() } : null };
      const ok = await confirmBox("Create this card?", `${KIND_NAMES[body.kind]}: ${body.title}\n${when(body.starts_at)} to ${when(body.ends_at)}\nIt takes turns with challenge cards once "More feed cards" is switched on.`, "Create");
      if (!ok) return;
      if (await act(e.target, () => api("POST", "/feed-cards/admin", body), "Card created")) RENDER.feedcards(main);
    }});
    // How often (all feed cards, challenges included)
    const L = d.limits, S = d.settings;
    const NAMES = { chance_pct: "% of feed pages that get a card", daily: "Cards a day per person", gap_minutes: "Minutes between two cards",
      new_viewer_hours: "Hours before someone new gets one on their first page", first_pos: "Earliest place on a page (after N posts)", last_pos: "Latest place on a page" };
    const inputs = {};
    const settingRows = Object.keys(L).map((k) => { inputs[k] = el("input", { type: "number", min: L[k][1], max: L[k][2], value: S[k] });
      return el("label", { class: "field" }, el("span", { text: `${NAMES[k] || k} (${L[k][1]}–${L[k][2]}, normal ${L[k][0]})` }), inputs[k]); });
    const saveSettings = el("button", { class: "btn secondary", text: "Save how often", onclick: async (e) => {
      const body = {}; for (const k of Object.keys(inputs)) body[k] = Math.round(Number(inputs[k].value));
      if (await act(e.target, () => api("PUT", "/feed-cards/admin-settings", body), "Saved: applies straight away")) RENDER.feedcards(main);
    }});
    const pill = { live: "green", upcoming: "amber", ended: "grey" };
    const TITLE = Object.fromEntries(d.titles.map((t) => [t.id, t.title])), CH = Object.fromEntries(d.challenges.map((c) => [c.id, "#" + c.hashtag]));
    const target = (t) => t.type === "screen" ? (SCREEN_NAMES[t.value] || t.value) : t.type === "profile" ? "@" + (t.username || t.value)
      : t.type === "tv" ? "Wano TV: " + (TITLE[t.value] || "a title no longer live") : t.type === "challenge" ? (CH[t.value] || "a challenge that ended") : t.value;
    main.replaceChildren(...head("Feed cards", "Wano TV titles, announcements and sponsors as full-screen cards between posts. They take turns with challenge cards and share their limits. Needs the \"More feed cards\" switch (app 2.3.83)."),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "New card" }),
          el("label", { class: "field" }, el("span", { text: "Kind" }), f.kind),
          el("label", { class: "field" }, el("span", { text: "Title" }), f.title),
          el("label", { class: "field" }, el("span", { text: "Words" }), f.body),
          el("label", { class: "field" }, el("span", { text: "Button" }), f.cta),
          el("label", { class: "field" }, el("span", { text: "Picture (a Wano TV card uses the title's poster if empty)" }), f.image, f.file),
          el("label", { class: "field" }, el("span", { text: "The button opens" }), f.ttype, f.tvPick, f.chPick, f.tvalue, f.screen),
          el("label", { class: "field" }, el("span", { text: "Sponsor" }), f.sponsor),
          el("div", { class: "two", style: "gap: 10px;" },
            el("label", { class: "field" }, el("span", { text: "Starts" }), f.starts),
            el("label", { class: "field" }, el("span", { text: "Ends (30 days at most)" }), f.ends)),
          el("label", { class: "field" }, el("span", { text: "Only in these countries" }), f.countries),
          el("label", { class: "field" }, el("span", { text: "Only known adults (18+)" }), f.adults), create),
        el("div", {},
          el("div", { class: "card" }, el("h3", { text: "Cards" }), d.cards.length ? el("table", {}, el("tbody", {}, ...d.cards.map((c) => el("tr", {},
            el("td", {}, el("div", { style: "font-weight: 600;", text: c.title }),
              el("div", { class: "small muted", text: `${KIND_NAMES[c.kind] || c.kind}${c.sponsor ? " · " + c.sponsor.name : ""} · opens ${target(c.target)}` }),
              el("div", { class: "small muted", text: `${when(c.starts_at)} – ${when(c.ends_at)}${c.countries.length ? " · " + c.countries.join(", ") : ""}${c.adults_only ? " · 18+" : ""}` }),
              el("div", { class: "small", text: `Shown ${c.stats.served} · on screen ${c.stats.seen} · tapped ${c.stats.tap}` })),
            el("td", {}, el("span", { class: "pill " + pill[c.state], text: c.state })),
            el("td", { style: "text-align: right;" }, c.state !== "ended" ? el("button", { class: "btn ghost-danger small", text: "End now", onclick: async (e) => {
              if (!(await confirmBox(`End "${c.title}" now?`, "It stops showing straight away.", "End now", true))) return;
              if (await act(e.target, () => api("POST", `/feed-cards/admin/${c.id}/end`), "Card ended")) RENDER.feedcards(main);
            }}) : null))))) : el("div", { class: "empty", text: "No cards yet." })),
          el("div", { class: "card" }, el("h3", { text: "How often (all feed cards)" }),
            el("p", { class: "small muted", text: "Applies to challenge cards too. Changes apply straight away, no app update." }), ...settingRows, saveSettings))));
    sync();
  },

  async picks(main) {
    const rows = (await api("GET", "/admin/picks")).items;
    const video = el("input", { type: "text", placeholder: "Post link or post ID", maxlength: 500 });
    const note = el("input", { type: "text", placeholder: "Why we love it (optional, shown on Discover)", maxlength: 140 });
    const add = el("button", { class: "btn", text: "Make it a Wano Pick", onclick: async (e) => {
      if (!video.value.trim()) return toast("Paste a post link or ID", true);
      const ok = await confirmBox("Feature this post?", "It shows on Discover for 7 days and the creator gets a Wano Pick badge and a notification.", "Feature");
      if (!ok) return;
      if (await act(e.target, () => api("POST", "/admin/picks", { video: video.value.trim(), note: note.value.trim() }), "Added to Wano Picks")) RENDER.picks(main);
    }});
    const checkOut = el("div", { class: "small" });
    const check = el("button", { class: "btn secondary", text: "Check this post", onclick: async (e) => {
      if (!video.value.trim()) return toast("Paste a post link or ID", true);
      let c;
      try { c = await api("GET", `/admin/picks/check?video=${encodeURIComponent(video.value.trim())}`); }
      catch (err) { return toast(err.message || "Couldn't check that post", true); }
      const pct = (x) => (x === null || x === undefined ? "–" : `${Math.round(x * 100)}%`);
      checkOut.replaceChildren(
        el("div", { style: "font-weight: 600; margin-top: 8px;", text: `@${c.creator || "?"}${c.category ? " · " + c.category : " · no category"}${c.ai_label ? " · AI label" : ""}` }),
        el("div", { text: `${num(c.views)} views · ${pct(c.watched_to_end_rate)} watched to the end (usual for them: ${pct(c.creators_usual_rate)})` }),
        el("div", { text: `${num(c.likes)} likes · ${num(c.comments)} comments · ${num(c.shares)} shares · ${num(c.reports)} reports` }),
        ...c.warnings.map((w) => el("div", { style: "color: #B42318; font-weight: 600;", text: "⚠ " + w })));
    }});
    const who = el("input", { type: "text", placeholder: "@username or post link", maxlength: 200 });
    const tv = el("button", { class: "btn secondary", text: "Mark as featured on Wano TV", onclick: async (e) => {
      if (!who.value.trim()) return toast("Type a username", true);
      const ok = await confirmBox("Mark as featured on Wano TV?", "They get the final step of the Road to Wano TV and a notification. 18+ only. You can take the step back, but not the notification.", "Mark");
      if (!ok) return;
      await act(e.target, () => api("POST", "/admin/wano-tv", { creator: who.value.trim() }), "Marked as featured on Wano TV");
    }});
    const tvUndo = el("button", { class: "btn secondary", text: "Undo", onclick: async (e) => {
      if (!who.value.trim()) return toast("Type a username", true);
      const ok = await confirmBox("Take back 'On Wano TV'?", "The step goes back to not done. A notification already sent can't be recalled.", "Take back");
      if (!ok) return;
      await act(e.target, () => api("POST", "/admin/wano-tv/undo", { creator: who.value.trim() }), "Taken back");
    }});
    main.replaceChildren(...head("Wano Picks", "Posts the Wano team features on Discover. Each stays 7 days."),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "New pick" }),
          el("label", { class: "field" }, el("span", { text: "Post" }), video),
          el("label", { class: "field" }, el("span", { text: "Note" }), note), el("div", { class: "row" }, check, add), checkOut,
          el("h3", { text: "Road to Wano TV", style: "margin-top: 24px;" }),
          el("p", { class: "small muted", text: "The last step on a creator's ladder: featured on Wano TV. Creators credited on a live Wano TV title get it by themselves." }),
          el("label", { class: "field" }, el("span", { text: "Creator" }), who), el("div", { class: "row" }, tv, tvUndo)),
        el("div", { class: "card" }, el("h3", { text: "Live picks" }), rows.length ? el("table", {}, el("tbody", {}, ...rows.map((p) => el("tr", {},
          el("td", {}, el("div", { style: "font-weight: 600;", text: "@" + (p.creator.username || "") }),
            el("div", { class: "small muted", text: p.note || p.title || "" }),
            el("div", { class: "small muted", text: "until " + when(p.until) })),
          el("td", { style: "text-align: right;" }, el("button", { class: "btn ghost-danger small", text: "Remove", onclick: async (e) => {
            if (!(await confirmBox("Remove this pick?", "It leaves Discover now. The creator keeps the badge.", "Remove", true))) return;
            if (await act(e.target, () => api("DELETE", `/admin/picks/${p.id}`), "Pick removed")) RENDER.picks(main);
          }})))))) : el("div", { class: "empty", text: "No picks yet." }))));
  },

  async studio(main) {
    const [accts, pend, done] = await Promise.all([api("GET", "/admin/studio/accounts"),
      api("GET", "/admin/studio/drafts?state=pending"), api("GET", "/admin/studio/drafts")]);
    counts.studio = pend.items.length; drawNav();
    const active = accts.items.filter((a) => a.active);
    const acct = el("select", {}, ...active.map((a) => el("option", { value: a.id, text: "@" + a.username })));
    const file = el("input", { type: "file", accept: "video/mp4,video/quicktime,video/*", id: "studio-file" });
    const title = el("input", { type: "text", maxlength: 100, placeholder: "Title" });
    const caption = el("textarea", { rows: 4, maxlength: 2200, placeholder: "Caption with #hashtags" });
    // Photo posts (studio_photos switch): 1-10 photos, a line under each, the language, up to 5,000 characters.
    const kind = el("select", { id: "studio-kind" }, el("option", { value: "video", text: "Video" }), el("option", { value: "photo", text: "Photo post (photos and words)" }));
    const photos = el("input", { type: "file", accept: "image/jpeg,image/png,image/heic,image/webp", multiple: true, id: "studio-photos" });
    const lines = el("textarea", { rows: 3, placeholder: "A line under each photo: one line per photo, in order (optional)", id: "studio-lines" });
    const lang = el("input", { type: "text", maxlength: 24, placeholder: "Written in, e.g. English, Luganda (optional)", id: "studio-lang" });
    const videoOnly = el("label", { class: "field" }, el("span", { text: "Video" }), file);
    const photoOnly = el("div", { style: "display: none;" },
      el("label", { class: "field" }, el("span", { text: "Photos (1-10, the first is the cover)" }), photos),
      el("label", { class: "field" }, el("span", { text: "Lines under the photos" }), lines),
      el("label", { class: "field" }, el("span", { text: "Written in" }), lang));
    kind.onchange = () => {
      const p = kind.value === "photo";
      videoOnly.style.display = p ? "none" : ""; photoOnly.style.display = p ? "" : "none";
      caption.maxLength = p ? 5000 : 2200; caption.placeholder = p ? "The words of the post (up to 5,000 characters)" : "Caption with #hashtags";
    };
    const ai = el("input", { type: "checkbox", id: "studio-ai" });
    const local = (d) => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    const when = el("input", { type: "datetime-local", value: local(new Date(Date.now() + 864e5)) });
    const progress = el("div", { class: "small muted", id: "studio-progress" });
    const save = el("button", { class: "btn", id: "studio-save", text: "Upload and send for review", onclick: async (e) => {
      if (!acct.value) return toast("Add a house account first", true);
      if (kind.value === "photo") {
        const list = [...(photos.files || [])];
        if (!list.length || list.length > 10) return toast("Choose 1 to 10 photos", true);
        if (list.some((x) => x.size > 20 * 1024 * 1024)) return toast("A photo is over 20 MB", true);
        e.target.disabled = true;
        try {
          const urls = [];
          for (let i = 0; i < list.length; i++) {
            progress.textContent = "Uploading photo " + (i + 1) + " of " + list.length + "…";
            const fd = new FormData(); fd.append("photo", list[i]);
            urls.push((await apiForm("/admin/studio/photo", fd)).url);
          }
          const at = new Date(when.value);
          await api("POST", "/admin/studio/drafts", { account_id: acct.value, kind: "photo", images: urls,
            photo_lines: lines.value.split("\n").slice(0, urls.length), language: lang.value.trim() || null,
            title: title.value.trim(), caption: caption.value, ai: ai.checked, scheduled_for: isNaN(at) ? null : at.toISOString() });
          progress.textContent = "";
          toast("Draft saved: waiting for approval");
          RENDER.studio(main);
        } catch (err) { progress.textContent = ""; toast(err.message, true); }
        finally { e.target.disabled = false; }
        return;
      }
      const f = file.files && file.files[0];
      if (!f) return toast("Choose a video file", true);
      if (f.size > 190 * 1024 * 1024) return toast("Video is over 190 MB", true);
      e.target.disabled = true;
      try {
        progress.textContent = "Getting an upload link…";
        const up = await api("POST", "/admin/studio/upload-url", { filename: f.name });
        progress.textContent = "Uploading " + Math.round(f.size / 1048576) + " MB to Cloudflare…";
        const fd = new FormData(); fd.append("file", f);
        const r = await fetch(up.upload_url, { method: "POST", body: fd });
        if (!r.ok) throw new Error("Upload to Cloudflare failed (" + r.status + ")");
        const at = new Date(when.value);
        await api("POST", "/admin/studio/drafts", { account_id: acct.value, stream_uid: up.stream_uid,
          title: title.value.trim(), caption: caption.value, ai: ai.checked, scheduled_for: isNaN(at) ? null : at.toISOString() });
        progress.textContent = "";
        toast("Draft saved: waiting for approval");
        RENDER.studio(main);
      } catch (err) { progress.textContent = ""; toast(err.message, true); }
      finally { e.target.disabled = false; }
    }});
    const who = el("input", { type: "text", placeholder: "@username", maxlength: 200 });
    const addAcct = el("button", { class: "btn secondary small", text: "Make house account", onclick: async (e) => {
      if (!who.value.trim()) return;
      const ok = await confirmBox("Make this a Wano house account?", "Studio posts can then be published on it after approval.", "Confirm");
      if (ok && await act(e.target, () => api("POST", "/admin/studio/accounts", { creator: who.value.trim(), on: true }), "House account added")) RENDER.studio(main);
    }});
    const card = (d) => el("div", { class: "card", "data-draft": d.id },
      el("div", { class: "row space" }, el("div", {}, el("div", { style: "font-weight: 700;", text: "@" + (d.account.username || "") + " · " + (d.title || "(no title)") }),
        el("div", { class: "small muted", text: (d.scheduled_for ? "for " + when_(d.scheduled_for) : "post now") + (d.ai ? " · Made with AI" : "") })),
        d.kind === "photo" ? el("span", { class: "small muted", text: d.images.length + " photo" + (d.images.length === 1 ? "" : "s") })
          : el("a", { class: "btn secondary small", href: "https://watch.videodelivery.net/" + d.stream_uid, target: "_blank", rel: "noopener", text: "Watch" })),
      d.kind === "photo" ? el("div", { class: "row", style: "gap: 6px; flex-wrap: wrap; margin-top: 8px;" },
        ...d.images.map((u, i) => el("figure", { style: "margin: 0; width: 96px;" },
          el("img", { src: u, alt: "Photo " + (i + 1), style: "width: 96px; height: 120px; object-fit: cover; border-radius: 8px;" }),
          el("figcaption", { class: "small muted", text: ((d.writing && d.writing.lines) || [])[i] || "" })))) : null,
      el("p", { class: "small", style: "white-space: pre-wrap;", text: d.caption || "" }),
      el("div", { class: "row" },
        el("button", { class: "btn small", text: "Approve", onclick: async (e) => {
          const ok = await confirmBox("Approve this post?", "It goes live on @" + d.account.username + (d.scheduled_for ? " at " + when_(d.scheduled_for) : " now") + ".", "Approve");
          if (ok && await act(e.target, () => api("POST", `/admin/studio/drafts/${d.id}/approve`, {}), "Approved")) RENDER.studio(main);
        }}),
        el("button", { class: "btn ghost-danger small", text: "Reject", onclick: async (e) => {
          const note = window.prompt ? (window.prompt("Why? (optional)") || "") : "";
          if (await act(e.target, () => api("POST", `/admin/studio/drafts/${d.id}/reject`, { note }), "Rejected")) RENDER.studio(main);
        }})));
    const when_ = (v) => { try { return new Date(v + (String(v).endsWith("Z") ? "" : "Z")).toLocaleString(); } catch (e) { return v; } };
    const history = done.items.filter((d) => d.state !== "pending").slice(0, 30);
    main.replaceChildren(...head("Studio", "Posts for Wano's own accounts. Nothing goes live until you approve it."),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "New post" }),
          active.length ? null : el("p", { class: "small muted", text: "No house accounts yet. Add one below." }),
          el("label", { class: "field" }, el("span", { text: "Account" }), acct),
          el("label", { class: "field" }, el("span", { text: "Kind" }), kind),
          videoOnly, photoOnly,
          el("label", { class: "field" }, el("span", { text: "Title" }), title),
          el("label", { class: "field" }, el("span", { text: "Caption" }), caption),
          el("label", { class: "field" }, el("span", { text: "Goes live at" }), when),
          el("label", { class: "row", style: "gap: 8px; margin: 8px 0;" }, ai, el("span", { text: "Made with AI (AI voice or visuals)" })),
          save, progress,
          el("h3", { text: "House accounts", style: "margin-top: 24px;" }),
          el("div", { class: "small", text: accts.items.map((a) => "@" + a.username).join(", ") || "None" }),
          // studio_photos: fix how a house account's name shows (e.g. "Africa News Now").
          ...accts.items.map((a) => {
            const nm = el("input", { type: "text", maxlength: 50, value: a.display_name || "", "aria-label": "Name shown for @" + a.username });
            return el("div", { class: "row", style: "gap: 8px; margin-top: 6px; align-items: center;" },
              el("span", { class: "small", style: "min-width: 120px;", text: "@" + a.username }), nm,
              el("button", { class: "btn secondary small", text: "Save name", onclick: async (e) => {
                if (await act(e.target, () => api("POST", `/admin/studio/accounts/${a.id}/name`, { display_name: nm.value }), "Name saved")) RENDER.studio(main);
              }}));
          }),
          el("div", { class: "row", style: "gap: 8px; margin-top: 8px;" }, who, addAcct)),
        el("div", {}, el("h3", { text: `Waiting for approval (${pend.items.length})` }),
          ...(pend.items.length ? pend.items.map(card) : [el("div", { class: "empty", text: "Nothing waiting." })]),
          el("h3", { text: "Recent", style: "margin-top: 16px;" }),
          ...(history.length ? history.map((d) => el("div", { class: "small", style: "padding: 6px 0;",
            text: `${d.state === "approved" ? "✓" : "✕"} @${d.account.username} · ${d.title || "(no title)"}${d.note ? " — " + d.note : ""}` })) : [el("div", { class: "small muted", text: "No history yet." })]))));
  },

  async films(main, filter) {
    const LABEL = { new: "New", reviewing: "Under review", shortlisted: "Shortlisted", selected: "Selected", declined: "Declined", licensed: "Licensed", published: "Published" };
    const r = await api("GET", "/admin/film-submissions" + (filter ? `?status=${filter}` : ""));
    counts.films = r.counts.new || 0; drawNav();
    const tabs = el("div", { class: "tabs" },
      el("button", { class: filter ? "" : "on", text: "All", onclick: () => RENDER.films(main) }),
      ...r.statuses.map((s) => el("button", { class: filter === s ? "on" : "", text: `${LABEL[s]} (${num(r.counts[s])})`, onclick: () => RENDER.films(main, s) })));
    const detail = el("div");
    const open = async (ref) => {
      const f = await api("GET", `/admin/film-submissions/${encodeURIComponent(ref)}`);
      const pick = el("select", {}, ...r.statuses.map((s) => el("option", { value: s, text: LABEL[s], selected: s === f.status })));
      const note = el("textarea", { rows: 3, placeholder: "Team notes (only the team sees these)" }); note.value = f.note || "";
      const line = (k, v) => v ? el("div", { style: "margin: 4px 0;" }, el("span", { class: "muted", text: k + ": " }), v) : null;
      const link = (u) => safeUrl(u) ? el("a", { href: u, target: "_blank", rel: "noopener", text: u }) : u;
      detail.replaceChildren(el("div", { class: "card" },
        el("h3", { text: `${f.film_title} · ${f.ref}` }),
        el("div", { class: "two" },
          el("div", {},
            line("Filmmaker", `${f.full_name} · ${f.email}${f.phone ? " · " + f.phone : ""}`),
            line("From", [f.city, f.country].filter(Boolean).join(", ")),
            line("Company", f.production_company),
            line("Film", `${f.category} · ${f.runtime} · ${f.year_completed} · represents ${f.country_represented}`),
            line("Languages", `${f.languages} · subtitles: ${f.subtitles}`),
            line("Watch", link(f.viewing_link)), line("Password", f.viewing_password), line("Trailer", f.trailer_link ? link(f.trailer_link) : null),
            line("Sent", when(f.created_at)),
            el("p", { style: "white-space: pre-wrap; margin-top: 10px;", text: f.synopsis })),
          f.poster ? el("img", { src: f.poster, alt: "Poster", style: "max-width: 100%; max-height: 420px; border-radius: 10px;" }) : el("div", { class: "empty", text: "No poster" })),
        el("div", { class: "row", style: "gap: 8px; margin-top: 12px; align-items: flex-start;" }, pick, note),
        el("button", { class: "btn", style: "margin-top: 8px;", text: "Save", onclick: async (e) => {
          if (await act(e.target, () => api("POST", `/admin/film-submissions/${encodeURIComponent(f.ref)}/status`, { status: pick.value, note: note.value }), "Saved")) RENDER.films(main, filter);
        } }),
        (f.history || []).length ? el("div", { class: "small muted", style: "margin-top: 8px;", text: f.history.map((h) => `${LABEL[h.status] || h.status} by ${h.by} ${String(h.at).slice(0, 16).replace("T", " ")}`).join(" · ") }) : null));
      detail.scrollIntoView({ behavior: "smooth" });
    };
    const table = r.rows.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Sent", "Film", "Filmmaker", "Category", "Status", ""].map((h) => el("th", { text: h })))),
      el("tbody", {}, ...r.rows.map((f) => el("tr", {}, el("td", { text: String(f.created_at || "").slice(0, 10) }),
        el("td", {}, el("div", { style: "font-weight: 600;", text: f.film_title }), el("div", { class: "small muted", text: f.ref })),
        el("td", { text: `${f.full_name} · ${f.country}` }), el("td", { text: `${f.category} · ${f.runtime}` }),
        el("td", { text: LABEL[f.status] || f.status }),
        el("td", {}, el("button", { class: "btn small secondary", text: "Open", onclick: () => open(f.ref) }))))))
      : el("div", { class: "empty", text: "No submissions here yet." });
    main.replaceChildren(...head("Film submissions", "Films sent from wanoafrica.com/tv/submit. Every submission is saved here, even if the email to the team fails. Move each one along: New → Under review → Shortlisted → Selected → Licensed → Published (or Declined)."),
      tabs, el("div", { class: "card" }, table), detail);
  },

  async tvtitles(main, openId) {
    const r = await api("GET", "/admin/tv/titles");
    const STATUS = { live: "Live", hidden: "Hidden", coming_soon: "Coming soon" };
    const detail = el("div");
    const table = r.items.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["", "Title", "Status", "Film", "Subtitles", "Ready?", ""].map((h) => el("th", { text: h })))),
      el("tbody", {}, ...r.items.map((t) => el("tr", {},
        el("td", {}, safeUrl(t.poster) ? el("img", { src: t.poster, alt: "", style: "width: 40px; height: 60px; object-fit: cover; border-radius: 4px;" }) : null),
        el("td", {}, el("div", { style: "font-weight: 600;", text: t.title }), el("div", { class: "small muted", text: `${t.type === "series" ? `Series · ${t.episodes} episodes` : "Film"} · ${t.age_rating || "no rating"} · ${t.owner_email || "no owner email"}` })),
        el("td", { text: STATUS[t.status] + (t.status === "coming_soon" && t.coming_at ? ` (${t.coming_at})` : "") + (t.status === "coming_soon" && t.premiere_at ? ` · goes Live ${t.premiere_at.slice(0, 16).replace("T", " ")} UTC` : "") }),
        el("td", { text: t.film === "cloudflare" ? "Cloudflare" : t.film === "spaces" ? "Spaces" : (t.episodes ? "In episodes" : "—") }),
        el("td", { text: String(t.captions) }),
        el("td", { class: "small", text: (tvWaitingForPremiere(t) ? "Scheduled" : t.problems.length ? `${t.problems.length} to fix` : "✓") + (t.has_trailer === false ? (t.trailer_pending ? " · trailer processing" : " · no trailer") : "") }),
        el("td", {}, el("button", { class: "btn small secondary", text: "Open", onclick: () => tvEditor(main, detail, t.id) }))))))
      : el("div", { class: "empty", text: "No titles yet." });
    main.replaceChildren(...head("Wano TV titles", "Add and edit what's on Wano TV. A new title starts Hidden; it can only go Live once everything the app needs is there. Films can be uploaded straight to Cloudflare from here, or keep using a film already on Spaces by pasting its master.m3u8 link."),
      el("div", { class: "row", style: "gap: 8px; margin-bottom: 12px;" }, el("button", { class: "btn", text: "New title", onclick: () => tvEditor(main, detail, null) })),
      el("div", { class: "card" }, table), detail);
    if (openId) tvEditor(main, detail, openId);
  },

  async tvreports(main) {
    const r = await api("GET", "/admin/tv/reports");
    const box = el("div");
    const set = (row) => {
      const em = el("input", { type: "email", maxlength: 200, placeholder: "owner@example.com" }); em.value = row.owner_email || "";
      const nm = el("input", { type: "text", maxlength: 120, placeholder: "Name (optional)" }); nm.value = row.owner_name || "";
      return el("div", { class: "row", style: "gap: 6px;" }, em, nm, el("button", { class: "btn small", text: "Save", onclick: async (e) => {
        if (await act(e.target, () => api("PUT", `/admin/tv/titles/${row.id}/owner`, { owner_email: em.value.trim(), owner_name: nm.value.trim() }), "Saved")) RENDER.tvreports(main);
      } }));
    };
    const preview = async (row, btn) => {
      const out = await act(btn, () => api("POST", `/admin/tv/titles/${row.id}/report/preview`, { month: r.next_month }));
      if (!out) return;
      const frame = el("iframe", { sandbox: "", style: "width: 100%; height: 640px; border: 1px solid #ddd; border-radius: 8px; background: #fff;" });
      frame.srcdoc = out.html;
      const to = el("input", { type: "email", placeholder: "Your email for a test" });
      box.replaceChildren(el("div", { class: "card" }, el("h3", { text: out.subject }),
        el("div", { class: "small muted", text: `Goes to: ${out.to || "nobody yet: add the owner's email"}` }), frame,
        el("div", { class: "row", style: "gap: 6px; margin-top: 8px;" }, to, el("button", { class: "btn small secondary", text: "Send me a test", onclick: async (e) => {
          const res = await act(e.target, () => api("POST", `/admin/tv/titles/${row.id}/report/test`, { month: r.next_month, to: to.value.trim() }));
          if (res) toast(res.sent ? `Test sent to ${res.to}` : (res.reason || "Couldn't send"), !res.sent);
        } }))));
      box.scrollIntoView({ behavior: "smooth" });
    };
    const rows = r.rows.map((row) => el("tr", {},
      el("td", {}, el("div", { style: "font-weight: 600;", text: row.title }), el("div", { class: "small muted", text: row.status + (row.submission_ref ? ` · ${row.submission_ref}` : "") })),
      el("td", {}, set(row), row.ok ? el("div", { class: "small muted", text: row.owner_source === "submission" ? "From their submission" : "Typed by the team" }) : el("div", { class: "small", style: "color: #B91C1C; font-weight: 600;", text: "Missing: no report can be sent" })),
      el("td", { class: "small", text: row.last ? `${row.last.month}: ${row.last.state}${row.last.to ? " to " + row.last.to : ""}` : "None yet" }),
      el("td", {}, el("button", { class: "btn small secondary", text: "Preview", onclick: (e) => preview(row, e.target) }))));
    main.replaceChildren(...head("Wano TV owner reports", "Wano posts every title on Wano TV. Each title's owner gets last month's numbers by email on the 1st of every month (09:00 Kampala), from the tv_monthly_reports switch. Each title gets one report a month, never two."),
      el("div", { class: "card" },
        el("p", {}, el("b", { text: r.on ? "Sending is ON." : "Sending is OFF" }), r.on ? " Reports go out automatically on the 1st." : " (turn on tv_monthly_reports in Feature switches)."),
        r.missing_live ? el("p", { style: "color: #B91C1C; font-weight: 600;", text: `${r.missing_live} live title(s) have no owner email. Add them below.` }) : el("p", { class: "muted", text: "Every live title has an owner email." }),
        el("div", { class: "row", style: "gap: 8px;" },
          el("button", { class: "btn small secondary", text: "Fill from submissions", onclick: async (e) => { const o = await act(e.target, () => api("POST", "/admin/tv/reports/autofill"), "Done"); if (o) { toast(`Filled ${o.filled}`); RENDER.tvreports(main); } } }),
          el("button", { class: "btn small", text: `Send ${r.next_month} reports now`, onclick: async (e) => {
            if (!confirm(`Email the ${r.next_month} report to every owner who hasn't had it yet?`)) return;
            const o = await act(e.target, () => api("POST", "/admin/tv/reports/send-now"));
            if (o) { toast(`Sent ${o.sent}, failed ${o.failed}, missing email ${o.missing_owner}`); RENDER.tvreports(main); }
          } }))),
      el("div", { class: "card" }, el("table", {}, el("thead", {}, el("tr", {}, ...["Title", "Owner (gets the report)", "Last report", ""].map((h) => el("th", { text: h })))), el("tbody", {}, ...rows))),
      box);
  },

  async tvnumbers(main, days) {
    days = days || 30;
    const r = await api("GET", `/admin/tv/stats?days=${days}`);
    const playback = await api("GET", `/admin/tv/playback-stats?days=${days}`);
    const tabs = el("div", { class: "tabs" }, ...[7, 30, 60].map((d) => el("button", { class: d === days ? "on" : "", text: `${d} days`, onclick: () => RENDER.tvnumbers(main, d) })));
    const max = Math.max(1, ...r.by_day.map((d) => d.plays));
    const bars = el("div", { style: "display: flex; align-items: flex-end; gap: 2px; height: 90px; margin: 8px 0;" },
      ...r.by_day.map((d) => el("div", { title: `${d.day}: ${d.plays} plays`, style: `flex: 1; background: var(--primary); opacity: .8; border-radius: 2px 2px 0 0; height: ${Math.max(2, Math.round(d.plays / max * 88))}px;` })));
    const H = ["Title", "Plays", "Started", "Finished", "Avg watched", "My List", "Hearts", "Reminders", "Downloads", "Strip shown → taps"];
    const playbackTable = el("div", { class: "card" }, el("h3", {text: "Playback sessions · trailers and episodes"}), el("p", {class:"small muted",text:"Sessions count actual playback. Completion and average position include signed-out devices. Only new app versions report these."}), el("table", {}, el("thead", {}, el("tr", {}, ...["Title / episode", "Starts", "Completed", "Avg reached", "Errors", "Stopped at <25 / 25–50 / 50–75 / 75–100%"].map(x => el("th",{text:x})))), el("tbody",{}, ...playback.items.map(x => el("tr", {}, el("td",{text:(r.items.find(t => t.id === x.title_id)?.title || x.title_id) + (x.trailer ? " · Trailer" : " · " + (x.episode || "Film"))}), ...[x.starts,x.completed,x.avg_pct === null ? "–" : x.avg_pct + "%",x.errors,(x.stopped_quarters || []).join(" / ")].map(v => el("td",{text:String(v)})))))));
    main.replaceChildren(...head("Wano TV numbers", "Plays count once per person per title per day (signed in or not). Started, finished and how far people get come from signed-in viewers. Plays are kept 60 days."),
      tabs, playbackTable,
      ...((playback.recent_errors || []).length ? [el("div", { class: "card" }, el("h3", { text: "Why films didn't play" }),
        el("p", { class: "small muted", text: "What the phone's player said (app 2.3.63 and later). The same message many times on one title means that film needs fixing." }),
        el("table", {}, el("thead", {}, el("tr", {}, ...["Title", "Phone", "Message", "Times", "Last"].map((x) => el("th", { text: x })))),
          el("tbody", {}, ...playback.recent_errors.map((x) => el("tr", {}, el("td", { text: r.items.find((t) => t.id === x.title_id)?.title || x.title_id }),
            el("td", { text: x.platform || "?" }), el("td", { class: "small", text: x.detail }), el("td", { text: String(x.count) }), el("td", { class: "small", text: when(x.last) }))))))] : []),
      el("div", { class: "card" }, el("div", { class: "row space" }, el("h3", { text: `${num(r.total_plays)} plays` }), el("div", { class: "small muted", text: `${num(r.people_started)} people have ever started a title` })), bars),
      el("div", { class: "card" }, r.items.length ? el("table", {}, el("thead", {}, el("tr", {}, ...H.map((h) => el("th", { text: h })))),
        el("tbody", {}, ...r.items.map((x) => el("tr", {}, el("td", { text: x.title + (x.status !== "live" ? ` (${x.status.replace("_", " ")})` : "") }),
          el("td", { text: num(x.plays) }), el("td", { text: num(x.started) }), el("td", { text: num(x.finished) }),
          el("td", { text: x.avg_pct === null ? "–" : x.avg_pct + "%" }), el("td", { text: num(x.my_list) }), el("td", { text: num(x.loves) }),
          el("td", { text: num(x.reminders) }), el("td", { text: num(x.downloads) }), el("td", { text: `${num(x.strip_shown)} → ${num(x.strip_taps)}` })))))
        : el("div", { class: "empty", text: "No titles yet." })));
  },

  async siteenq(main) {
    const r = await api("GET", "/admin/site/enquiries");
    counts.siteenq = r.counts.new || 0; drawNav();
    const KIND = { advertise: "Advertising", press: "Press", partner: "Partnership" };
    main.replaceChildren(...head("Website enquiries", "Advertising, press and partnership messages sent from wanoafrica.com. Every one is saved here, even if the email to the team fails."),
      el("div", { class: "card" }, r.rows.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Sent", "Type", "From", "Message", "Status", ""].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...r.rows.map((x) => el("tr", {}, el("td", { class: "small", text: when(x.created_at) }), el("td", { text: KIND[x.kind] || x.kind }),
          el("td", {}, el("div", { style: "font-weight: 600;", text: x.name + (x.company ? " · " + x.company : "") }),
            el("div", { class: "small muted", text: [x.email, x.phone, x.country, x.budget ? "Budget: " + x.budget : ""].filter(Boolean).join(" · ") })),
          el("td", { class: "small", style: "white-space: pre-wrap; max-width: 420px;", text: x.message }),
          el("td", { text: x.status }),
          el("td", {}, x.status === "new" ? el("button", { class: "btn small secondary", text: "Mark done", onclick: async (e) => {
            if (await act(e.target, () => api("POST", `/admin/site/enquiries/${x.id}/status`, { status: "done" }), "Done")) RENDER.siteenq(main);
          } }) : null))))) : el("div", { class: "empty", text: "No enquiries yet." })));
  },

  async sitemail(main) {
    const r = await api("GET", "/admin/site/newsletter");
    const dl = el("button", { class: "btn", text: "Download the list (CSV)", onclick: async (e) => {
      e.target.disabled = true;
      try {
        const res = await fetch(API + "/admin/site/newsletter.csv", { headers: { Authorization: "Bearer " + token } });
        if (!res.ok) throw new Error("Couldn't download (" + res.status + ")");
        const url = URL.createObjectURL(await res.blob());
        const a = el("a", { href: url, download: "wano-mailing-list.csv" }); document.body.append(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 5000);
      } catch (err) { toast(err.message, true); } finally { e.target.disabled = false; }
    } });
    main.replaceChildren(...head("Mailing list", "People who signed up on wanoafrica.com for news about new films on Wano TV. Each email they get must include their unsubscribe link: wanoafrica.com/unsubscribe?token=…"),
      el("div", { class: "card" }, el("div", { class: "row space" }, el("h3", { text: `${num(r.counts.subscribed)} subscribed · ${num(r.counts.unsubscribed)} unsubscribed` }), dl),
        r.rows.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Email", "Interests", "From page", "Joined", ""].map((h) => el("th", { text: h })))),
          el("tbody", {}, ...r.rows.slice(0, 200).map((x) => el("tr", {}, el("td", { text: x.id }), el("td", { text: (x.interests || []).join(", ") }),
            el("td", { text: x.source || "" }), el("td", { class: "small", text: when(x.created_at) }),
            el("td", { class: "small muted", text: x.unsubscribed_at ? "unsubscribed" : "" })))))
          : el("div", { class: "empty", text: "Nobody yet." })));
  },

  async sitedel(main) {
    const r = await api("GET", "/admin/site/deletion");
    counts.sitedel = r.counts.new || 0; drawNav();
    main.replaceChildren(...head("Account deletion requests", "From wanoafrica.com/help/delete-account, for people who can't delete their account in the app (Profile > Settings > Delete account). Before deleting, check the request comes from the account's own email or phone: reply to them first. Google Play and the App Store require this page."),
      el("div", { class: "card" }, r.rows.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Sent", "Ref", "Account", "Reply to", "Reason", "Status", ""].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...r.rows.map((x) => el("tr", {}, el("td", { class: "small", text: when(x.created_at) }), el("td", { text: x.ref }),
          el("td", { text: x.account }), el("td", { text: x.email }), el("td", { class: "small", text: x.reason || "" }), el("td", { text: x.status }),
          el("td", {}, x.status === "new" ? el("div", { class: "row", style: "gap: 6px;" },
            el("button", { class: "btn small secondary", text: "Done", onclick: async (e) => { if (await act(e.target, () => api("POST", `/admin/site/deletion/${x.ref}/status`, { status: "done" }), "Marked done")) RENDER.sitedel(main); } }),
            el("button", { class: "btn small secondary", text: "Not theirs", onclick: async (e) => { if (await act(e.target, () => api("POST", `/admin/site/deletion/${x.ref}/status`, { status: "rejected" }), "Marked")) RENDER.sitedel(main); } })) : null)))))
        : el("div", { class: "empty", text: "No requests." })));
  },

  async tvstrip(main) {
    const r = await api("GET", "/admin/tv-strip?days=7");
    const pct = (x) => (x === null || x === undefined ? "–" : `${Math.round(x * 100)}%`);
    main.replaceChildren(...head("Wano TV strip", "The last 7 days: how often each film's ticket was shown, tapped (opened the film) and closed. Turn on with the Wano TV strip switch."),
      el("div", { class: "card" }, r.items.length ? el("table", {}, el("thead", {}, el("tr", {},
          ...["Film", "Shown", "Tapped", "Closed", "Tap rate", "Close rate"].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...r.items.map((x) => el("tr", {}, el("td", { text: x.title }), el("td", { text: num(x.shown) }),
          el("td", { text: num(x.tap) }), el("td", { text: num(x.close) }), el("td", { text: pct(x.tap_rate) }),
          el("td", { text: pct(x.close_rate) }))))) : el("div", { class: "empty", text: "Nothing shown yet." }),
        el("div", { class: "small muted", style: "margin-top: 10px;", text: `Rules: after ${Math.round(r.rules.after_portion * 100)}% of a video, never in the first ${r.rules.min_posts} posts, ${r.rules.gap_posts}+ posts apart, at most ${r.rules.max_per_session} a session, ${r.rules.show_seconds} s on screen, none for a week after ${r.rules.closes_per_week} closes.` })),
      stripRulesCard(r.rules, () => RENDER.tvstrip(main)));
  },

  async categories(main) {
    const r = await api("GET", "/admin/category-requests");
    counts.categories = r.items.length; drawNav();
    main.replaceChildren(...head("Points categories", "What creators can pick when posting (the More categories switch shows all 16). Suggestions from creators whose content fits none:"),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "Suggested by creators" }), r.items.length ? el("table", {}, el("tbody", {},
          ...r.items.map((q) => el("tr", {}, el("td", {}, el("div", { style: "font-weight: 600;", text: q.name }),
            el("div", { class: "small muted", text: `${q.count} ${q.count === 1 ? "person" : "people"}` })),
            el("td", { style: "text-align: right;" }, el("button", { class: "btn small secondary", text: "Dismiss", onclick: async (e) => {
              if (await act(e.target, () => api("DELETE", `/admin/category-requests/${encodeURIComponent(q.id)}`), "Dismissed")) RENDER.categories(main);
            } })))))) : el("div", { class: "empty", text: "No suggestions yet." })),
        el("div", { class: "card" }, el("h3", { text: "Categories now" }),
          el("div", { class: "small muted", text: "Adding one is a small server change: ask Claude." }),
          ...r.categories.map((c) => el("div", { text: c.label })))));
  },

  async celebrations(main, openSlug) {
    const r = await api("GET", "/admin/celebrations");
    const LANGS = [["en", "English"], ["fr", "French"], ["pt", "Portuguese"], ["es", "Spanish"], ["sw", "Kiswahili"], ["ha", "Hausa"],
      ["yo", "Yoruba"], ["ig", "Igbo"], ["tw", "Twi"], ["lg", "Luganda"], ["zu", "isiZulu"], ["am", "Amharic"], ["so", "Somali"], ["ar", "Arabic"]];
    const KINDS = ["national", "faith", "culture", "community", "diaspora", "global"];
    const today = new Date().toISOString().slice(0, 10);
    const soon = new Date(Date.now() + 45 * 864e5).toISOString().slice(0, 10);
    const items = r.items;
    const endOf = (c) => new Date(Date.parse(c.date + "T00:00:00Z") + ((c.days || 1) - 1) * 864e5).toISOString().slice(0, 10);
    const live = (c) => !c.paused && c.date <= soon && endOf(c) >= today;      // in Coming up now, or on today
    const needs = (c) => live(c) && !c.settled;
    const ready = items.filter(live).length;
    counts.celebrations = items.filter(needs).length; drawNav();
    const MONTHS = ["All months", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
    const month = el("select", { style: "width: auto;" }, ...MONTHS.map((m, i) => el("option", { value: i, text: m })));
    const show = el("select", { style: "width: auto;" }, el("option", { value: "all", text: "Everything" }), el("option", { value: "needs", text: "Needs attention (next 45 days)" }),
      el("option", { value: "ready", text: "Showing now (next 45 days)" }), el("option", { value: "guess", text: "Date not confirmed yet" }));
    const find = el("input", { type: "text", placeholder: "Search a name, #tag or country code", maxlength: 60, style: "flex: 1; min-width: 200px;" });
    const list = el("tbody");
    const editor = el("div");
    const badge = (t, cls) => el("span", { class: "pill " + (cls || ""), style: "margin-right: 4px;", text: t });
    const dateText = (c) => c.days > 1 ? `${c.date} · ${c.days} days` : c.date;

    function draw() {
      const m = Number(month.value), q = find.value.trim().toLowerCase().replace(/^#/, "");
      const rows = items.filter((c) => (!m || Number(c.date.slice(5, 7)) === m)
        && (show.value !== "needs" || needs(c)) && (show.value !== "ready" || live(c))
        && (show.value !== "guess" || !c.settled)
        && (!q || c.title.toLowerCase().includes(q) || (c.hashtag || "").toLowerCase().includes(q) || (c.countries || []).some((x) => x.toLowerCase() === q)));
      list.replaceChildren(...rows.map((c) => el("tr", {},
        el("td", { style: "width: 84px;" }, c.art ? el("img", { src: c.art, alt: "", loading: "lazy", width: 72, height: 48, style: "border-radius: 6px; display: block;" }) : null),
        el("td", {}, el("div", { style: "font-weight: 600;", text: c.title }),
          el("div", { class: "small muted", text: `${dateText(c)} · #${c.hashtag} · ${(c.countries || []).join(" ") || "everyone"}` }),
          el("div", { style: "margin-top: 4px;" },
            c.paused ? badge("Paused", "red") : live(c) ? badge("Showing now", "green") : endOf(c) < today ? badge("Over", "grey")
              : badge("Comes on " + new Date(Date.parse(c.date + "T00:00:00Z") - 45 * 864e5).toISOString().slice(0, 10), "grey"),
            c.settled ? null : badge(c.date_is === "moon" ? "Moon date: confirm" : "Date: confirm", "amber"),
            c.adult_shelf ? badge("Adults' posts only") : null,
            null)),
        el("td", { style: "text-align: right;" }, el("button", { class: "btn small secondary", text: "Edit", onclick: () => edit(c) })))));
      if (!rows.length) list.replaceChildren(el("tr", {}, el("td", { colspan: 3 }, el("div", { class: "empty", text: "Nothing matches." }))));
    }

    function edit(c) {
      const f = {
        title: el("input", { type: "text", value: c.title, maxlength: 80 }),
        date: el("input", { type: "date", value: c.date }),
        days: el("input", { type: "number", min: 1, max: 62, value: c.days || 1, style: "width: 90px;" }),
        date_is: el("select", {}, ...[["fixed", "Fixed date"], ["moon", "Moon date (confirm near the day)"], ["confirm", "Confirm near the day"]]
          .map(([v, t]) => el("option", { value: v, text: t, selected: c.date_is === v }))),
        confirmed: el("input", { type: "checkbox", checked: !!c.confirmed }),
        kind: el("select", {}, ...KINDS.map((k) => el("option", { value: k, text: k, selected: c.kind === k }))),
        countries: el("input", { type: "text", value: (c.countries || []).join(" "), placeholder: "UG KE NG (empty = everyone)" }),
        hashtag: el("input", { type: "text", value: c.hashtag || "", maxlength: 30 }),
        challenge_id: el("input", { type: "text", value: c.challenge_id || "", placeholder: "Challenge id (optional)" }),
        note: el("textarea", { rows: 3, maxlength: 300 }, c.note || ""),
        paused: el("input", { type: "checkbox", checked: !!c.paused }),
        adult_shelf: el("input", { type: "checkbox", checked: !!c.adult_shelf }),
        faith: el("input", { type: "checkbox", checked: !!c.faith }),
      };
      const greet = Object.fromEntries(LANGS.map(([k]) => [k, el("input", { type: "text", maxlength: 120, value: (c.greetings || {})[k] || "" })]));
      const check = (label, box, hint) => el("label", { class: "field", style: "display: flex; gap: 8px; align-items: flex-start;" }, box,
        el("span", {}, label, hint ? el("div", { class: "small muted", text: hint }) : null));
      const field = (label, input) => el("label", { class: "field" }, el("span", { text: label }), input);
      const save = async (btn) => {
        // Send only what changed, so an untouched "confirmed" never re-confirms a moved date.
        const now = {
          title: f.title.value.trim(), date: f.date.value, days: Number(f.days.value), date_is: f.date_is.value,
          confirmed: f.confirmed.checked, kind: f.kind.value, hashtag: f.hashtag.value.trim().replace(/^#/, ""),
          countries: f.countries.value.toUpperCase().split(/[\s,]+/).filter(Boolean),
          challenge_id: f.challenge_id.value.trim() || null, note: f.note.value.trim(),
          paused: f.paused.checked, adult_shelf: f.adult_shelf.checked, faith: f.faith.checked,
          greetings: Object.fromEntries(LANGS.map(([k]) => [k, greet[k].value.trim()]).filter(([, v]) => v)),
        };
        const was = { ...c, countries: c.countries || [], greetings: c.greetings || {}, note: c.note || "", challenge_id: c.challenge_id || null };
        const body = {};
        for (const k of Object.keys(now)) if (JSON.stringify(now[k]) !== JSON.stringify(k === "countries" ? [...was[k]].sort() : was[k])) body[k] = now[k];
        if (body.countries) body.countries.sort();
        if (JSON.stringify(body.countries) === JSON.stringify([...was.countries].sort())) delete body.countries;
        if (!Object.keys(body).length) { toast("Nothing changed"); return; }
        if (body.paused === true && !(await confirmBox("Pause this celebration?", `${now.title} disappears from the app straight away, with its page, reminders and stamps.`, "Pause it", true))) return;
        const out = await act(btn, () => api("PUT", `/admin/celebrations/${encodeURIComponent(c.slug)}`, body), "Saved");
        if (out) RENDER.celebrations(main, c.slug);
      };
      editor.replaceChildren(el("div", { class: "card" },
        el("div", { style: "display: flex; gap: 16px; align-items: flex-start; flex-wrap: wrap;" },
          c.art ? el("img", { src: c.art, alt: "", width: 240, height: 160, style: "border-radius: 10px;" }) : null,
          el("div", { style: "flex: 1; min-width: 260px;" }, el("h3", { text: c.title }),
            el("div", { class: "small muted", text: c.settled ? "Date is settled: reminders go out." : "Date not confirmed: the app says \"expected\" and sends no reminders until you tick Confirmed." }))),
        el("div", { class: "two" },
          el("div", {},
            field("Name", f.title), field("First day", f.date), field("How many days", f.days), field("Date", f.date_is),
            check("Confirmed", f.confirmed, "Tick once the moon is sighted or the organisers announce the date. Moving the date un-ticks it."),
            field("Kind", f.kind), field("Countries (empty shows it to everyone)", f.countries),
            field("Hashtag (posts with it fill the page)", f.hashtag), field("Challenge (optional)", f.challenge_id), field("Picture description (read aloud to people using a screen reader)", f.note)),
          el("div", {},
            el("div", { class: "small muted", style: "margin-bottom: 8px;", text: `Greetings: the fixed words on greeting cards and reminders. Empty English uses the ready-made one: "${c.greeting_default || c.title}". Other languages fall back to English; ask a native speaker for each.` }),
            ...LANGS.map(([k, n]) => field(n, greet[k])),
            check("Paused", f.paused, "Hides it from the app straight away. Untick to bring it back."),
            check("Adults' posts only", f.adult_shelf, "For festivals where children are at the centre: only posts by known adults show on its page."),
            check("Faith day (no flag)", f.faith))),
        el("div", { style: "display: flex; gap: 8px;" },
          el("button", { class: "btn", text: "Save", onclick: (e) => save(e.target) }),
          el("button", { class: "btn secondary", text: "Close", onclick: () => editor.replaceChildren() }))));
      editor.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    month.onchange = draw; show.onchange = draw; find.oninput = draw;
    main.replaceChildren(...head("Celebrations", `${num(items.length)} celebrations · ${num(ready)} showing now. Each comes on by itself 45 days before its date, with a ready-made English greeting. Confirm moon dates when they're announced; pause any one to hide it.`),
      ...(items.length ? [] : [el("div", { class: "card" }, el("p", { text: "The 2027 list isn't loaded yet." }),
        el("button", { class: "btn", text: "Load the 2027 list", onclick: async (e) => {
          const out = await act(e.target, () => api("POST", "/admin/celebrations/import"));
          if (out) { toast(`Loaded ${out.added}`); RENDER.celebrations(main); }
        } }))]),
      editor,
      el("div", { class: "card" }, el("div", { style: "display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 12px;" }, month, show, find),
        el("table", {}, list),
        el("div", { style: "margin-top: 12px;" }, el("button", { class: "btn small secondary", text: "Update from the 2027 list", onclick: async (e) => {
          const out = await act(e.target, () => api("POST", "/admin/celebrations/import"));
          if (out) { toast(`Added ${out.added}, ready-made greetings for ${out.filled}. Nothing you edited changed.`); RENDER.celebrations(main); }
        } }))));
    draw();
    if (openSlug) { const c = items.find((x) => x.slug === openSlug); if (c) edit(c); }
  },

  async cities(main) {
    const r = await api("GET", "/admin/home-ground/requests");
    counts.cities = r.items.length; drawNav();
    const name = el("input", { type: "text", placeholder: "City name", maxlength: 60 });
    const cc = el("input", { type: "text", placeholder: "Country code, e.g. ug", maxlength: 2, style: "width: 120px;" });
    const resetName = el("input", { type: "text", placeholder: "@username", maxlength: 40 });
    const add = async (btn, n, c) => {
      if (await act(btn, () => api("POST", "/admin/home-ground/cities", { name: n, country: c }), `Added ${n}`)) RENDER.cities(main);
    };
    main.replaceChildren(...head("Home Ground cities", `${num(r.cities)} cities people can pick. Requests from people who couldn't find theirs:`),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "Requested cities" }), r.items.length ? el("table", {}, el("tbody", {},
          ...r.items.map((q) => el("tr", {}, el("td", {}, el("div", { style: "font-weight: 600;", text: q.name }),
            el("div", { class: "small muted", text: `${q.country_name} · ${q.count} ${q.count === 1 ? "person" : "people"}` })),
            el("td", { style: "text-align: right;" }, el("button", { class: "btn small", text: "Add", onclick: (e) => add(e.target, q.name, q.country) })))))) :
          el("div", { class: "empty", text: "No requests yet." })),
        el("div", { class: "card" }, el("h3", { text: "Add a city" }),
          el("label", { class: "field" }, el("span", { text: "City" }), name),
          el("label", { class: "field" }, el("span", { text: "Country (2 letters)" }), cc),
          el("button", { class: "btn", text: "Add city", onclick: (e) => add(e.target, name.value.trim(), cc.value.trim().toLowerCase()) }))),
      el("div", { class: "card" }, el("h3", { text: "Reset someone's Home Ground" }),
        el("div", { class: "small muted", text: "Clears their city so they can pick again now, without the 30-day wait." }),
        el("label", { class: "field" }, el("span", { text: "Username" }), resetName),
        el("button", { class: "btn", text: "Reset", onclick: async (e) => {
          const u = resetName.value.trim().replace(/^@/, "");
          if (u && await act(e.target, () => api("POST", "/admin/home-ground/reset", { username: u }), `Reset @${u}`)) resetName.value = "";
        } })));
  },

  // ---------------------------------------------------------- moderation (safe_ban)
  async mod(main) {
    let reasons;
    try { reasons = await api("GET", "/mod/reasons"); }
    catch (e) { main.replaceChildren(...head("Moderation", "Turn on Safe ban and remove (Feature switches) to use this page.")); return; }
    const [inbox, appeals, recent] = await Promise.all([api("GET", "/mod/inbox"), api("GET", "/mod/appeals"), api("GET", "/mod/actions?days=7")]);
    const reasonSel = () => el("select", { style: "max-width: 200px;" }, ...reasons.reasons.map((r) => el("option", { value: r.key, text: r.label })));
    const key = () => Math.random().toString(36).slice(2) + Date.now().toString(36);
    const doAct = async (btn, path, body, label) => {
      const out = await act(btn, () => api("POST", path, { ...body, key: key() }), label);
      if (out && out.id) toast(label + " — Undo is on the Moderation page for 10 minutes");
      if (out) RENDER.mod(main);
    };
    const lookup = el("input", { type: "text", maxlength: 40, placeholder: "User ID" });
    const cardBox = el("div", {});
    const showCard = async (uid) => {
      const c = await act(null, () => api("GET", `/mod/users/${encodeURIComponent(uid)}/card`));
      if (!c) return;
      const why = reasonSel(), note = el("input", { type: "text", maxlength: 500, placeholder: "Note (staff only)" });
      const message = el("textarea", { rows: 5, maxlength: 600, placeholder: "Optional message the person will receive (otherwise the standard rule explanation)", "aria-label": "Warning message to recipient" });
      const hours = el("select", {}, ...reasons.limit_hours.map((h) => el("option", { value: h, text: h === 24 ? "24 hours" : h === 72 ? "3 days" : "7 days" })));
      const sug = el("span", { class: "small muted" });
      why.addEventListener("change", async () => { const s = await act(null, () => api("GET", `/mod/suggest?user_id=${c.id}&reason=${why.value}`)); if (s) sug.textContent = "Suggested next step: " + s.step.replace("_", " "); });
      cardBox.replaceChildren(el("div", { class: "card" },
        el("h3", { text: `${c.display_name || ""} @${c.username || ""}` }),
        el("p", { class: "small muted", text: `${c.account_days ?? "?"} days old · ${num(c.followers)} followers · ${num(c.posts)} posts · app ${c.app_version || "?"} · ${c.age == null ? "no birthday" : c.teen ? `TEEN (${c.age})` : `adult (${c.age})`} · ${c.email || "no email"} · ${c.phone || "no phone"}` }),
        el("p", { class: "small", text: `State: ${c.state}${c.evidence ? " (kept as evidence)" : ""} · warnings: ${c.recent} in 90 days, ${c.lifetime} ever · reports on posts: ${c.reports_on_posts} · held comments: ${c.held_comments} · failed uploads: ${c.failed_uploads}` }),
        el("div", { class: "row", style: "gap: 6px; flex-wrap: wrap;" }, why, note, sug),
        el("label", { text: "Warning message (visible to recipient)" }), message,
        el("div", { class: "row", style: "gap: 6px; margin-top: 8px; flex-wrap: wrap;" },
          el("button", { class: "btn small secondary", text: "Warn", onclick: (e) => doAct(e.target, "/mod/actions/warn", { user_id: c.id, reason: why.value, note: note.value, ...(message.value.trim() ? { message: message.value.trim() } : {}) }, "Warned") }),
          hours, el("button", { class: "btn small secondary", text: "Limit", onclick: (e) => doAct(e.target, "/mod/actions/limit", { user_id: c.id, reason: why.value, hours: Number(hours.value), note: note.value }, "Limited") }),
          c.state === "frozen" ? el("button", { class: "btn small", text: "Lift suspension", onclick: (e) => doAct(e.target, "/mod/actions/unfreeze", { user_id: c.id, reason: why.value, note: note.value }, "Suspension lifted") })
            : el("button", { class: "btn small ghost-danger", text: "Suspend", onclick: async (e) => {
              if (!(await confirmBox("Suspend this account?", "Frozen and hidden, nothing deleted. Undo for 10 minutes.", "Suspend", true))) return;
              doAct(e.target, "/mod/actions/freeze", { user_id: c.id, reason: why.value, note: note.value }, "Suspended"); } }),
          el("button", { class: "btn small secondary", text: "Change birthday", onclick: async (e) => {
            const b = prompt("New birthday (YYYY-MM-DD). Only after checking it with the person:");
            if (!b) return;
            const r = prompt("Why? (kept in the account's history)");
            if (!r) return;
            if (await act(e.target, () => api("POST", `/admin/users/${c.id}/birthday`, { birthday: b.trim(), reason: r.trim() }), "Birthday changed")) showCard(c.id); } }),
          c.state === "frozen" ? el("button", { class: "btn small secondary", text: c.evidence ? "Stop keeping as evidence" : "Keep as evidence", onclick: async (e) => {
            if (await act(e.target, () => api("POST", `/mod/users/${c.id}/evidence`, { on: !c.evidence }), "Saved")) showCard(c.id); } }) : null,
          c.state === "frozen" ? el("button", { class: "btn small ghost-danger", text: "Wipe (owners, after 30 days)", onclick: async (e) => {
            const typed = prompt("This deletes the account's posts and pictures for good. Type the username to confirm:");
            if (!typed) return;
            if (await act(e.target, () => api("POST", `/mod/users/${c.id}/wipe`, { confirm: typed.trim() }), "Wiped")) showCard(c.id); } }) : null),
        c.actions && c.actions.length ? el("table", { style: "margin-top: 8px;" }, el("tbody", {}, ...c.actions.map((a) => el("tr", {},
          el("td", { text: when(a.at) }), el("td", { text: a.kind }), el("td", { text: a.reason_label }), el("td", { text: a.state }), el("td", { text: a.by || "" }))))) : null));
    };
    const item = (it) => {
      const why = reasonSel();
      const btns = [];
      if (it.type === "comment") btns.push(el("button", { class: "btn small secondary", text: "Hide comment", onclick: (e) => doAct(e.target, "/mod/actions/hide-comment", { comment_id: it.id, reason: why.value }, "Comment hidden") }));
      if (it.type === "post") btns.push(el("button", { class: "btn small secondary", text: "Hide post", onclick: (e) => doAct(e.target, "/mod/actions/hide-post", { post_id: it.id, reason: why.value }, "Post hidden") }));
      if (it.user_id) btns.push(el("button", { class: "btn small secondary", text: "Account", onclick: () => { lookup.value = it.user_id; showCard(it.user_id); } }));
      return el("tr", {},
        el("td", {}, it.urgent ? el("span", { class: "pill red", text: "URGENT" }) : null, el("span", { class: "pill grey", text: it.type }),
          el("div", { class: "small", text: it.text || "" }),
          el("div", { class: "small muted", text: `${it.reasons || ""} · ${it.reports} report(s) · reporters ${((it.reporter_days || []).join(", ") || "?")} days old · ${when(it.at)}` })),
        el("td", {}, why, ...btns));
    };
    main.replaceChildren(...head("Moderation", "Freeze and hide, never wipe: every action needs a reason, can be undone for 10 minutes and is listed below. Child-safety reports come first."),
      el("div", { class: "card" }, el("h3", { text: "Look up an account" }), el("div", { class: "row", style: "gap: 8px;" }, lookup,
        el("button", { class: "btn small", text: "Open", onclick: () => lookup.value.trim() && showCard(lookup.value.trim()) })), cardBox),
      el("div", { class: "card" }, el("h3", { text: `Reports inbox (${inbox.items.length})` }),
        inbox.items.length ? el("table", {}, el("tbody", {}, ...inbox.items.map(item))) : el("div", { class: "empty", text: "Nothing waiting." })),
      el("div", { class: "card" }, el("h3", { text: `Appeals (${appeals.items.length})` }),
        appeals.items.length ? el("table", {}, el("tbody", {}, ...appeals.items.map((ap) => el("tr", {},
          el("td", {}, el("div", { text: ap.text }), ap.rude ? el("span", { class: "pill red", text: "rude words" }) : null,
            el("div", { class: "small muted", text: `${ap.decision ? ap.decision.kind + " · " + ap.decision.reason_label : ""} · ${when(ap.at)}` })),
          el("td", {}, el("button", { class: "btn small", text: "Reverse", onclick: async (e) => { if (await act(e.target, () => api("POST", `/mod/appeals/${ap.id}`, { outcome: "reversed" }), "Reversed")) RENDER.mod(main); } }),
            el("button", { class: "btn small secondary", text: "Keep decision", onclick: async (e) => { if (await act(e.target, () => api("POST", `/mod/appeals/${ap.id}`, { outcome: "upheld" }), "Kept")) RENDER.mod(main); } })))))) : el("div", { class: "empty", text: "No appeals." })),
      el("div", { class: "card" }, el("h3", { text: `Last 7 days: ${recent.items.length} actions, ${recent.card_views} account looks` }),
        recent.items.length ? el("table", {}, el("tbody", {}, ...recent.items.map((a) => el("tr", {},
          el("td", { text: when(a.at) }), el("td", { text: a.kind }), el("td", { text: a.reason_label }), el("td", { text: a.by || "" }), el("td", { text: a.state }),
          el("td", {}, a.state === "done" && a.undo_until && Date.parse(a.undo_until + (String(a.undo_until).endsWith("Z") ? "" : "Z")) > Date.now()
            ? el("button", { class: "btn small secondary", text: "Undo", onclick: async (e) => { if (await act(e.target, () => api("POST", `/mod/actions/${a.id}/undo`), "Undone")) RENDER.mod(main); } }) : null))))) : el("div", { class: "empty", text: "No actions yet." })));
  },

  async staff(main) {
    let r;
    try { r = await api("GET", "/mod/staff"); }
    catch (e) { main.replaceChildren(...head("Staff", "Turn on Safe ban and remove (Feature switches) to manage staff.")); return; }
    const who = el("input", { type: "text", maxlength: 40, placeholder: "User ID" });
    const role = el("select", {}, ...["moderator", "admin", "owner"].map((x) => el("option", { value: x, text: x })));
    const official = el("input", { type: "text", maxlength: 40, placeholder: "User ID of the Wano Team account" });
    main.replaceChildren(...head("Staff", "Moderators work in the app after a 6-digit code from an authenticator app. Admin and owner need an admin account. Staff must be 18 or over. Until someone is made owner, every admin counts as one."),
      el("div", { class: "card" }, el("table", {}, el("tbody", {}, ...r.items.map((u) => el("tr", {},
        el("td", { text: `${u.display_name || ""} @${u.username || ""}` }), el("td", { text: u.role }),
        el("td", { text: u.has_code ? "code set" : "no code yet" }),
        el("td", {}, el("button", { class: "btn small secondary", text: "New code", onclick: async (e) => {
            if (!(await confirmBox("Make a new staff code?", "Their old code and sessions stop working. The new secret is shown once: type it into their authenticator app.", "Make code"))) return;
            const out = await act(e.target, () => api("POST", `/mod/staff/${u.id}/code`));
            if (out) confirmBox("Staff code secret (shown once)", `Secret: ${out.secret}\n\nIn Google Authenticator or similar: add a code, enter a setup key, paste the secret.`, "Done");
          } }),
          el("button", { class: "btn small ghost-danger", text: "Remove", onclick: async (e) => {
            if (!(await confirmBox("Remove from staff?", "They lose staff tools at once.", "Remove", true))) return;
            if (await act(e.target, () => api("POST", "/mod/staff", { user_id: u.id, role: null }), "Removed")) RENDER.staff(main); } }))))))),
      el("div", { class: "card" }, el("h3", { text: "Add or change" }), el("div", { class: "row", style: "gap: 8px;" }, who, role,
        el("button", { class: "btn small", text: "Save", onclick: async (e) => { if (await act(e.target, () => api("POST", "/mod/staff", { user_id: who.value.trim(), role: role.value }), "Saved")) RENDER.staff(main); } }))),
      el("div", { class: "card" }, el("h3", { text: "Wano Team badge" }), el("p", { class: "small muted", text: "Only the official account gets the badge. Owners only." }),
        el("div", { class: "row", style: "gap: 8px;" }, official,
          el("button", { class: "btn small", text: "Give badge", onclick: (e) => act(e.target, () => api("POST", "/mod/official", { user_id: official.value.trim(), on: true }), "Badge on") }),
          el("button", { class: "btn small secondary", text: "Take away", onclick: (e) => act(e.target, () => api("POST", "/mod/official", { user_id: official.value.trim(), on: false }), "Badge off") }))),
      el("div", { class: "card" }, el("h3", { text: "Lost phone?" }),
        el("button", { class: "btn ghost-danger", text: "Sign out every staff session now", onclick: async (e) => {
          if (!(await confirmBox("Sign out all staff?", "Every moderator has to enter a code again.", "Sign out all", true))) return;
          act(e.target, () => api("POST", "/mod/sessions/end-all"), "All staff sessions ended"); } })),
      el("div", { class: "card" }, el("h3", { text: "Staff watching in For You" }),
        el("p", { class: "small muted", text: "Takes everything staff and admin accounts watched, liked and saved out of Recombee (US and EU), so moderating reported posts doesn't shape For You. The accounts stay. Safe to run again. New staff activity is kept out by the \"Staff activity counts nowhere\" switch." }),
        el("div", { class: "row", style: "gap: 8px; align-items: center;" },
          el("button", { class: "btn small secondary", text: "Clear staff history", onclick: async (e) => {
            if (!(await confirmBox("Clear staff history from Recombee?", "Deletes past views, likes and saves of every staff and admin account from both Recombee databases. Can't be undone.", "Clear", true))) return;
            if (await act(e.target, () => api("POST", "/recombee/clear-staff"), "Started")) RENDER.staff(main); } }),
          (() => { const out = el("span", { class: "small muted", text: "" });
            api("GET", "/recombee/clear-staff").then((c) => {
              if (!c || !c.started_at) { out.textContent = "Not run yet."; return; }
              const n = Object.values(c.deleted || {}).reduce((a, b) => a + b, 0);
              out.textContent = `${c.running ? "Running" : "Last run"}: ${c.done_accounts}/${c.accounts} accounts, ${num(n)} removed${c.errors ? `, ${c.errors} errors` : ""}${c.finished_at ? `, finished ${when(c.finished_at)}` : ""}.`;
            }).catch(() => {});
            return out; })())));
  },

  async team(main) {
    let r;
    try { r = await api("GET", "/team/posts"); }
    catch (e) { main.replaceChildren(...head("Wano Team", "Turn on the Wano Team thread switch (and Safe ban) to post.")); return; }
    let image = null;
    const title = el("input", { type: "text", maxlength: 80, placeholder: "Wano now uses less data" });
    const body = el("textarea", { rows: 4, maxlength: 600, placeholder: "What's new, a tip, or a safety note. Never promise money." });
    const kind = el("select", {}, ...["update", "tip", "safety", "event"].map((k) => el("option", { value: k, text: k })));
    const alt = el("input", { type: "text", maxlength: 200, placeholder: "Describe the picture" });
    const adults = el("input", { type: "checkbox" });
    const file = el("input", { type: "file", accept: "image/jpeg,image/png,image/webp" });
    file.addEventListener("change", async () => {
      const form = new FormData(); form.append("file", file.files[0]);
      try {
        const res = await fetch(API + "/admin/announcements/image", { method: "POST", headers: { Authorization: "Bearer " + token }, body: form });
        const d = await res.json().catch(() => null);
        if (!res.ok) throw new Error((d && d.detail) || "Upload failed");
        image = d.image; toast("Picture ready");
      } catch (e) { toast(e.message, true); }
    });
    const noteNames = el("input", { type: "text", maxlength: 400, placeholder: "blaze, dan256, fikchemical (usernames)" });
    const noteTitle = el("input", { type: "text", maxlength: 80, placeholder: "Title" });
    const noteBody = el("textarea", { rows: 4, maxlength: 600, placeholder: "Your note. Never promise money." });
    main.replaceChildren(...head("Wano Team", (r.account ? "" : "No account has the Wano Team badge yet (Staff page). ") + "Posts appear in the official thread (app 2.3.60). They're never pushed. Account notices to one person are sent automatically."),
      el("div", { class: "two" },
        el("div", { class: "card" }, el("h3", { text: "Post" }), kind, title, body, file, alt,
          el("label", { class: "row", style: "gap: 8px; margin: 6px 0;" }, adults, el("span", { text: "Adults only" })),
          el("button", { class: "btn", text: "Post as Wano Team", onclick: async (e) => {
            if (!(await confirmBox("Post as Wano Team?", title.value, "Post"))) return;
            if (await act(e.target, () => api("POST", "/team/posts", { title: title.value.trim(), body: body.value.trim(), kind: kind.value,
              image, alt: alt.value.trim() || null, audience: { teens: !adults.checked } }), "Posted")) RENDER.team(main); } })),
        el("div", { class: "card" }, el("h3", { text: "Note to named people" }),
          el("div", { class: "small muted", text: "Up to 10 usernames. It lands in their Wano Team thread as a note to them only (older apps: a message from Wano Team). The same note is never sent twice to the same person." }),
          noteNames, noteTitle, noteBody,
          el("button", { class: "btn", text: "Send note", onclick: async (e) => {
            const usernames = noteNames.value.split(/[\s,]+/).map((t) => t.replace(/^@/, "").trim()).filter(Boolean);
            if (!(await confirmBox(`Send to ${usernames.length} ${usernames.length === 1 ? "person" : "people"}?`, noteTitle.value, "Send"))) return;
            const res = await act(e.target, () => api("POST", "/team/notes", { usernames, title: noteTitle.value.trim(), body: noteBody.value.trim() }), "Sent");
            if (res) toast(`Sent: ${res.sent.length}` + (res.already_sent.length ? `, already had it: ${res.already_sent.join(", ")}` : "") + (res.not_found.length ? `, not found: ${res.not_found.join(", ")}` : ""), !!res.not_found.length);
          } })),
        el("div", { class: "card" }, el("h3", { text: "Posted" }), r.items.length ? el("table", {}, el("tbody", {}, ...r.items.map((p) => el("tr", {},
          el("td", {}, el("div", { style: "font-weight: 600;", text: p.title }), el("div", { class: "small muted", text: p.body }), el("div", { class: "small muted", text: when(p.at) })),
          el("td", {}, el("button", { class: "btn small ghost-danger", text: "Remove", onclick: async (e) => { if (await act(e.target, () => api("DELETE", `/team/posts/${p.id}`), "Removed")) RENDER.team(main); } })))))) : el("div", { class: "empty", text: "Nothing posted yet." }))));
  },

  async switches(main) {
    const f = await api("GET", "/admin/features");
    let tst = await api("GET", "/admin/features/testers");
    const list = el("div", { class: "card" });
    // Testers mode (Dec 2026): a switch can be on for the testers below only.
    const names = el("input", { type: "text", maxlength: 600, placeholder: "eilmer, nasir (usernames)", style: "flex: 1;" });
    names.value = (tst.people || []).map((p) => p.username).filter(Boolean).join(", ");
    const testersCard = el("div", { class: "card" },
      el("h3", { text: "Testers" }),
      el("div", { class: "small muted", text: "Tick \"Testers only\" on a switch to turn it on just for these accounts (up to 20). Everyone else, and the server's background jobs, see it off. Testers may need to close and reopen the app." }),
      el("div", { class: "row", style: "gap: 8px; margin-top: 8px;" }, names, el("button", { class: "btn small", text: "Save testers", onclick: async (e) => {
        const r = await act(e.target, () => api("PUT", "/admin/features/testers", { usernames: names.value.split(/[\s,]+/).map((t) => t.replace(/^@/, "").trim()).filter(Boolean) }), "Testers saved");
        if (r) { tst = r; names.value = r.people.map((p) => p.username).filter(Boolean).join(", "); draw(cur); }
      } })));
    let cur = f;
    const draw = (state) => { cur = state; list.replaceChildren(...Object.keys(FEATURES).map((k) => {
      const only = el("input", { type: "checkbox", "aria-label": `${FEATURES[k][0]}: testers only` });
      only.checked = !!(tst.testers_only || {})[k];
      only.addEventListener("change", async () => {
        if (only.checked && !(tst.testers || []).length) { toast("Add testers first", true); only.checked = false; return; }
        const r = await act(null, () => api("PUT", "/admin/features/testers-only", { key: k, testers_only: only.checked }),
          only.checked ? `${FEATURES[k][0]}: on for testers` : `${FEATURES[k][0]}: not for testers`);
        if (r) { tst = r; draw(cur); } else only.checked = !only.checked;
      });
      const label = state[k] ? "On for everyone" : (tst.testers_only || {})[k] ? "On for testers only" : "Off";
      const t = el("button", { class: "toggle" + (state[k] ? " on" : ""), "aria-label": FEATURES[k][0], "aria-pressed": state[k] ? "true" : "false", "data-key": k });
      t.addEventListener("click", async () => {
        const on = !state[k];
        const sure = await confirmBox(`Turn ${FEATURES[k][0]} ${on ? "on" : "off"}?`,
          on ? "Everyone with the new app version sees it the next time they open the app." : "It disappears from the app the next time people open it. Nothing is deleted.",
          on ? "Turn on" : "Turn off", !on);
        if (!sure) return;
        t.disabled = true;
        const r = await act(null, () => api("PUT", "/admin/features", { key: k, on }), `${FEATURES[k][0]} is ${on ? "on" : "off"}`);
        t.disabled = false;
        if (r) draw(r);
      });
      return el("div", { class: "switch-row" }, el("div", { class: "txt" }, el("div", { class: "name", text: FEATURES[k][0] }),
        el("div", { class: "small muted", text: FEATURES[k][1] }),
        el("label", { class: "row small", style: "gap: 6px; margin-top: 4px;" }, only, el("span", { text: "Testers only" }), el("span", { class: "muted", text: " · " + label }))), t);
    })); };
    draw(f);
    const kill = el("button", { class: "btn ghost-danger", text: "Turn everything off", onclick: async (e) => {
      if (!(await confirmBox("Turn every feature off?", "Use this if something goes wrong. The app goes back to how it was before; nothing is deleted.", "Turn all off", true))) return;
      const r = await act(e.target, () => api("POST", "/admin/features/all-off"), "Everything is off");
      if (r) draw(r);
    }});
    main.replaceChildren(...head("Feature switches", "New features stay hidden until you switch them on here. Changes reach people the next time they open the app."),
      testersCard, list, el("div", { class: "row space" }, el("span", { class: "small muted", text: "Emergency" }), kill));
  },

  async updates(main) {
    const v = await api("GET", "/admin/app-version");
    const ROWS = [
      ["android", "Android", "Android phones on an older version see \"Update Available\" with only an Update Now button, which opens Google Play."],
      ["ios", "iPhone", "iPhones on an older version see the same box; Update Now opens the App Store."],
      ["all", "Older apps (both)", "Used when the Android or iPhone box is empty, and possibly by old versions such as 2.1.1. Set it last, only when both stores have the new version for everyone."],
    ];
    const card = el("div", { class: "card" });
    const draw = (state) => card.replaceChildren(...ROWS.map(([key, label, help]) => {
      const cur = state[key];
      const forced = cur && cur !== "0.0.0";
      const input = el("input", { type: "text", value: cur || "", placeholder: key === "all" ? "0.0.0 (not forced)" : "empty (not forced)",
        "aria-label": `${label} minimum version`, style: "max-width: 160px;" });
      const save = el("button", { class: "btn small", text: "Save", onclick: async (e) => {
        const val = input.value.trim();
        if (val && !/^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(val)) { toast("Write the version like 2.3.32", true); return; }
        const off = !val || val === "0.0.0";
        const sure = await confirmBox(off ? `Stop forcing updates on ${label}?` : `Force ${label} users to ${val}?`,
          off ? "Nobody will be asked to update on this platform." :
            `Everyone on ${label} with an older version gets a full-screen update box they can't close, the next time they open Wano. ` +
            `Only do this when ${val} is in the store for 100% of users. If it's still rolling out or waiting for review, people will be stuck.`,
          off ? "Stop forcing" : `Force ${val}`, !off);
        if (!sure) return;
        const r = await act(e.target, () => api("PUT", "/admin/app-version", { platform: key, version: val || null }),
          off ? `${label}: not forced` : `${label}: everyone below ${val} must update`);
        if (r) draw(r);
      }});
      return el("div", { class: "switch-row" },
        el("div", { class: "txt" }, el("div", { class: "name", text: `${label}: ${forced ? "update required below " + cur : "not forced"}` }),
          el("div", { class: "small muted", text: help })),
        el("div", { class: "row" }, input, save));
    }));
    draw(v);
    const rp = await api("GET", "/admin/review-prompt").catch(() => ({ android: false, ios: false }));
    const rcard = el("div", { class: "card" });
    const drawReview = (state) => rcard.replaceChildren(el("h3", { text: "Ask for a store rating" }),
      el("p", { class: "small muted", text: "When on, the app asks the store to show its own rating card on someone's 10th video in a session (every app version does this). Google keeps it rare and Apple shows it at most 3 times a year. More good ratings lift Wano in store search. Best turned on once the newest version has reached most people." }),
      ...[["android", "Android"], ["ios", "iPhone"]].map(([key, label]) => el("div", { class: "switch-row" },
        el("div", { class: "txt" }, el("div", { class: "name", text: `${label}: ${state[key] ? "asking" : "not asking"}` })),
        el("button", { class: "btn small" + (state[key] ? " secondary" : ""), text: state[key] ? "Stop asking" : "Start asking", onclick: async (e) => {
          const r = await act(e.target, () => api("PUT", "/admin/review-prompt", { platform: key, on: !state[key] }),
            state[key] ? `${label}: not asking` : `${label}: asking for ratings`);
          if (r) drawReview(r);
        } }))));
    drawReview(rp);
    main.replaceChildren(...head("Force update", "Make everyone on an old app version update before using Wano. Clear a box (or 0.0.0) to stop forcing. Below: asking for store ratings."),
      card, rcard,
      el("div", { class: "card" }, el("p", { class: "small muted", text:
        "Order: 1) the new version is at 100% in Google Play / released in the App Store, 2) set Android and iPhone here, 3) open Wano on a phone with an old version to see the box." })));
  },

  async speed(main) {
    const days = 7;
    const [p, si, pv] = await Promise.all([api("GET", `/admin/perf?days=${days}`), api("GET", "/admin/small-images"),
      api("GET", `/admin/perf/versions?days=${days}`).catch(() => ({ rows: [] }))]);
    const MET = { first_video: "App open → first video", video_start: "Video on screen → playing", stall: "Buffering pause", feed_load: "Feed page load", swipe_lag: "Longest freeze in a swipe", post_wait: "Tap Post → can leave the screen", first_video_new: "First launch after install → first video", first_video_guest: "App open → first video (not signed in)", first_video_member: "App open → first video (signed in)" };
    const s = (ms) => ms == null ? "–" : (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`);
    const t = si.totals || {};
    const mb = (b) => `${((b || 0) / 1048576).toFixed(1)} MB`;
    const walked = Object.entries(si.backlog_walked || {}).map(([k, v]) => `${k}: ${v ? "all done" : "in progress"}`).join(" · ") || "not started";
    const table = p.rows.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Country", "Connection", "What", "Count", "Typical (p50)", "Slow (p90)"].map((h) => el("th", { text: h })))),
      el("tbody", {}, ...p.rows.map((r) => el("tr", {}, el("td", { text: r.country }), el("td", { text: r.net }), el("td", { text: MET[r.metric] || r.metric }),
        el("td", { text: num(r.count) }), el("td", { text: s(r.p50) }), el("td", { text: s(r.p90) })))))
      : el("div", { class: "empty", text: "No timings yet. Turn on \"Speed measurement\" in Feature switches; phones on the new app start sending within a minute." });
    main.replaceChildren(...head("Speed", `How fast Wano is on real phones over the last ${days} days, by country.`),
      el("div", { class: "card" }, el("h3", { text: "Small picture copies" }),
        el("div", { text: `${num(si.done || 0)} pictures done · ${num(si.failed || 0)} failed · ${num(si.working || 0)} in progress` }),
        el("div", { class: "small muted", text: `Backlog: ${walked}` }),
        t.n ? el("div", { class: "small muted", text: `Originals ${mb(t.orig)} → avatars ${mb(t.w320)}, previews ${mb(t.w480)}` }) : null),
      el("div", { class: "card" }, el("h3", { text: "Timings" }), table),
      el("div", { class: "card" }, el("h3", { text: "By app version" }),
        el("p", { class: "small muted", text: "Is a new version slower or buffering more than the one before? Compare \"Buffering pause\" and \"Video on screen → playing\" between versions. Versions from 2.3.59 send their number; older iPhone apps are known from their connection; older Android apps show as \"older Android\"." }),
        pv.rows.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["App version", "What", "Count", "Typical (p50)", "Slow (p90)"].map((h) => el("th", { text: h })))),
          el("tbody", {}, ...pv.rows.map((r) => el("tr", {}, el("td", { text: r.version }), el("td", { text: MET[r.metric] || r.metric }),
            el("td", { text: num(r.count) }), el("td", { text: s(r.p50) }), el("td", { text: s(r.p90) })))))
          : el("div", { class: "empty", text: "No timings by version yet." })));
  },

  // The For You A/B report (GET /api/v1/metrics/for-you), readable here
  // instead of only as raw data: each variant, then where its posts came from.
  async foryou(main, days = 7) {
    const r = await api("GET", `/metrics/for-you?days=${days}`);
    const pct = (x) => (x === null || x === undefined ? "–" : `${(x * 100).toFixed(1)}%`);
    const COLS = ["Shown", "Watched", "Share watched", "Finished (90%+)", "Skipped (<20%)"];
    const cells = (x) => [el("td", { text: num(x.impressions) }), el("td", { text: pct(x.watch_rate) }),
      el("td", { text: pct(x.avg_portion) }), el("td", { text: pct(x.completion_rate) }), el("td", { text: pct(x.skip_rate) })];
    const variants = Object.entries(r.variants || {}).sort((a, b) => b[1].impressions - a[1].impressions);
    const pick = el("div", { class: "row" }, ...[7, 14, 30].map((d) => el("button", {
      class: "btn small " + (d === days ? "" : "secondary"), text: `Last ${d} days`, onclick: () => RENDER.foryou(main, d) })));
    const top = variants.length ? el("table", {}, el("thead", {}, el("tr", {}, el("th", { text: "Variant" }), ...COLS.map((h) => el("th", { text: h })))),
      el("tbody", {}, ...variants.map(([k, v]) => el("tr", {}, el("td", { text: k }), ...cells(v)))))
      : el("div", { class: "empty", text: "No For You impressions in this period." });
    // The gap between the two biggest variants, in points: what the test is about.
    let gap = null;
    if (variants.length >= 2) {
      const [[ka, a], [kb, b]] = variants;
      const d = (f) => ((a[f] - b[f]) * 100).toFixed(1);
      gap = el("p", { class: "small muted", text: `${ka} vs ${kb}: watched ${d("watch_rate")} pts, share watched ${d("avg_portion")} pts, finished ${d("completion_rate")} pts, skipped ${d("skip_rate")} pts (lower skip is better).` });
    }
    const per = variants.map(([k, v]) => {
      const rows = Object.entries(v.by_source || {}).sort((a, b) => b[1].impressions - a[1].impressions);
      return el("div", { class: "card" }, el("h3", { text: `${k}: where the posts came from` }),
        el("table", {}, el("thead", {}, el("tr", {}, el("th", { text: "Source" }), ...COLS.map((h) => el("th", { text: h })))),
          el("tbody", {}, ...rows.map(([src, x]) => el("tr", {}, el("td", { text: src }), ...cells(x))))));
    });
    main.replaceChildren(...head("For You report", `How people watched For You over the last ${days} days, per test variant and per source. \"Watched\" = shown and played; the other rates are out of the watched ones.`),
      pick, el("div", { class: "card" }, el("h3", { text: "By variant" }),
        r.mix_rollout === undefined ? null : el("p", { class: "small", text: `New people now: ${r.mix_rollout}% get the mix, ${100 - r.mix_rollout}% the old feed (Recombee only). The table still counts the old feed's posts shown in this period.` }),
        r.plus_rollout === undefined ? null : el("p", { class: "small", text: `Test inside the mix: ${r.plus_rollout}% of mix viewers get "mix_plus" (more trending posts and Wano Picks, fewer personal picks); compare it with "mix".` }),
        top, gap), ...per);
  },

  async groups(main) {
    const [r, v, c] = await Promise.all([api("GET", "/groups/admin/list"), api("GET", "/groups/admin"),
      api("GET", "/groups/admin/countries").catch(() => null)]);
    const make = el("button", { class: "btn secondary", text: "Make any missing built-in starter groups", onclick: async (e) => {
      if (!confirm("Make any missing built-in starter groups (country, diaspora and interest), run by @WanoTeam? Nobody sees them until the Groups switch is on.")) return;
      const out = await act(e.target, () => api("POST", "/groups/admin/starters"));
      if (out) { toast(`Made ${out.made.length}, ${out.already.length} already there`); RENDER.groups(main); }
    } });
    const actBtn = (g, action, label) => el("button", { class: "btn small secondary", text: label, onclick: async (e) => {
      if (await act(e.target, () => api("POST", "/groups/admin/" + g.id, { action }), "Done")) RENDER.groups(main);
    } });
    const answer = (x, outcome, label) => el("button", { class: "btn small " + (outcome === "removed" ? "danger" : "secondary"), text: label,
      onclick: async (e) => {
        const note = outcome === "kept" ? (window.prompt("Anything to add for the person who reported it? (optional)") || "") : "";
        if (await act(e.target, () => api("POST", "/groups/admin/reports/" + x.id, { outcome, note: note || null }), "Answered")) RENDER.groups(main);
      } });
    const REASON = { under_18: "May be under 18", scam_shield: "Scam shield (one group)", scam_shield_all: "Scam shield (all groups)" };
    main.replaceChildren(...head("Groups", "Community groups. Keep the Groups switch OFF until the lawyer has reviewed them; staff can prepare groups meanwhile."),
      c ? countriesCard(main, c) : null,
      el("div", { class: "card" }, el("h3", { text: `Reports (${num(v.reports.length)})` + (v.oldest_open_hours ? ` · oldest ${v.oldest_open_hours} h` : "") }),
        el("p", { class: "small muted", text: "Every report gets an answer the reporter can read in the app (with Groups safety on, they also get a notification). Removed hides the message for everyone; Kept shows it again if reports had hidden it. For \"May be under 18\", Kept lets the person back into groups; if they really are under 18, change their birthday in Users." }),
        v.reports.length ? el("table", {}, el("tbody", {}, ...v.reports.map((x) => el("tr", {}, el("td", { text: x.group || "–" }),
          el("td", { text: REASON[x.reason] || ((x.auto ? "Scam shield: " : "") + (x.reason || "")) }), el("td", { class: "small muted" }, el("div", { text: x.text || (x.about_user ? "Account " + x.about_user : "") }), blurredMedia(x.media)),
          el("td", { style: "text-align: right; white-space: nowrap;" }, answer(x, "removed", x.reason === "under_18" ? "Keep paused" : "Remove it"), answer(x, "kept", x.reason === "under_18" ? "Let back in" : "Keep it"))))))
          : el("div", { class: "empty", text: "No open reports." })),
      el("div", { class: "card" }, el("h3", { text: `All groups (${num(r.groups.length)})` }),
        r.groups.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Group", "Members", "Who joins", ""].map((h) => el("th", { text: h })))),
          el("tbody", {}, ...r.groups.map((g) => el("tr", {},
            el("td", {}, el("div", { style: "font-weight: 600;", text: g.name }),
              el("div", { class: "row small", style: "gap: 6px; margin-top: 4px;" },
                g.starter ? el("span", { class: "pill green", text: "Wano" }) : null,
                g.verified ? el("span", { class: "pill green", text: "Verified" }) : null,
                g.state === "hidden" ? el("span", { class: "pill grey", text: "Hidden" }) : null,
                g.link ? el("span", { class: "muted", text: g.link }) : null)),
            el("td", { text: num(g.members) }), el("td", { text: g.join_mode === "approve" ? "Admins approve" : "Anyone 18+" }),
            el("td", { style: "text-align: right; white-space: nowrap;" },
              g.verified ? actBtn(g, "unverify", "Unverify") : actBtn(g, "verify", "Verify"),
              g.state === "hidden" ? actBtn(g, "restore", "Restore") : actBtn(g, "hide", "Hide"))))))
          : el("div", { class: "empty", text: "No groups yet." }),
        el("div", { style: "margin-top: 10px;" }, make)));
  },

  async whatsapp(main) {
    const r = await api("GET", "/admin/whatsapp?days=28");
    const pct = (a, b) => (b ? `${Math.round((a / b) * 100)}%` : "–");
    const weeks = (r.weeks || []).slice().reverse();
    const steps = weeks.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Week of", "Sent to WhatsApp", "Video to Status", "Shared elsewhere", "Opens from WhatsApp", "Other link opens", "Android / iPhone opens", "Installs from WhatsApp", "Installs from other links"].map((h) => el("th", { text: h })))),
      el("tbody", {}, ...weeks.map((w) => el("tr", {}, el("td", { text: w.week }), el("td", { text: num(w.shared_wa) }), el("td", { text: num(w.shared_status || 0) }), el("td", { text: num(w.shared_other) }),
        el("td", { text: `${num(w.opens_wa)} (${pct(w.opens_wa, w.shared_wa)} of sends)` }), el("td", { text: num(w.opens_link) }),
        el("td", { text: `${num(w.opens_android)} / ${num(w.opens_ios)}` }), el("td", { text: num(w.installs_wa) }), el("td", { text: num(w.installs_link) })))))
      : el("div", { class: "empty", text: r.on ? "Nothing yet. Numbers start as people on app 2.3.62 share to WhatsApp." : "Turn on \"WhatsApp sharing\" in Feature switches to start counting." });
    const top = (r.top || []).length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Post", "Creator", "Sent to WhatsApp", "Opened from WhatsApp"].map((h) => el("th", { text: h })))),
      el("tbody", {}, ...r.top.map((t) => el("tr", {}, el("td", { text: t.title || t.video_id }), el("td", { text: t.creator ? `@${t.creator}` : "–" }),
        el("td", { text: num(t.shares) }), el("td", { text: num(t.opens) })))))
      : el("div", { class: "empty", text: "No posts sent to WhatsApp yet." });
    main.replaceChildren(...head("WhatsApp", "Wano's word of mouth: posts sent to WhatsApp, how many of those links get opened, and installs that follow. Last 4 weeks."),
      el("div", { class: "card" }, el("h3", { text: "Week by week" }),
        el("p", { class: "small muted", text: "Installs: Android only (Google Play tells the app where it came from; iPhone doesn't). iPhone installs from shared links show in App Store Connect under campaigns share_video and share_video_wa. A phone opening the same post twice in a day counts once." }), steps),
      el("div", { class: "card" }, el("h3", { text: "Most sent to WhatsApp" }),
        el("p", { class: "small muted", text: "What people forward: ideas for Wano Picks, the WhatsApp Channel and the next challenge." }), top));
  },

  async kampala(main) {
    const draw = (r, links) => {
      const pct = (v) => v == null ? "–" : `${v}%`;
      const linkOf = (name) => `wanoafrica.com/get?by=${name}`;
      const seg = (s) => el("div", { class: "card" }, el("h3", { text: s.name }),
        el("table", {}, el("thead", {}, el("tr", {}, ...["Week of", "Active", "Came back", "Came back %", "New", "New who came back", "Posted"].map((h) => el("th", { text: h })))),
          el("tbody", {}, ...s.rows.slice().reverse().map((x) => el("tr", {},
            el("td", { text: x.week + (x.partial ? " (so far)" : "") }), el("td", { text: num(x.active) }),
            el("td", { text: num(x.returning) }), el("td", { text: pct(x.return_pct) }), el("td", { text: num(x.new) }),
            el("td", { text: `${num(x.new_back)} (${pct(x.new_back_pct)})` }), el("td", { text: num(x.posters) }))))));
      const cr = r.creators || [];
      const creators = el("div", { class: "card" }, el("h3", { text: `${r.city.name} creators, last 4 weeks` }),
        el("p", { class: "small muted", text: "Who to thank, feature in Wano Picks and ask to bring friends." }),
        cr.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Creator", "Posts", "Views", "Followers", "Their invite link"].map((h) => el("th", { text: h })))),
          el("tbody", {}, ...cr.map((c) => el("tr", {}, el("td", { text: `@${c.username || c.id}${c.name ? " · " + c.name : ""}` }),
            el("td", { text: num(c.posts) }), el("td", { text: num(c.views) }), el("td", { text: num(c.followers) }),
            el("td", { class: "small", text: c.username ? linkOf(String(c.username).toLowerCase()) : "–" })))))
          : el("div", { class: "empty", text: "No posts from this city in the last 4 weeks." }));
      const lr = (links && links.rows) || [];
      const linkCard = el("div", { class: "card" }, el("h3", { text: "Invite links, last 30 days" }),
        el("p", { class: "small muted", text: "Taps on wanoafrica.com/get?by=name. Each phone goes straight to its store; a phone counts once per link per day. Installs from each link show in Play Console (campaign = the name) and App Store Connect (campaign get_name)." }),
        lr.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Link", "Android", "iPhone", "Other", "Total", "Last tap"].map((h) => el("th", { text: h })))),
          el("tbody", {}, ...lr.map((x) => el("tr", {}, el("td", { text: x.by === "none" ? "(no name)" : linkOf(x.by) }),
            el("td", { text: num(x.android) }), el("td", { text: num(x.ios) }), el("td", { text: num(x.other) }),
            el("td", { text: num(x.total) }), el("td", { text: x.last })))))
          : el("div", { class: "empty", text: "No taps yet. Give each creator their own link: wanoafrica.com/get?by=theirname" }));
      const again = el("button", { class: "btn secondary small", text: "Refresh", onclick: async (e) => {
        const out = await act(e.target, () => api("GET", "/admin/city-report?city=kampala&fresh=true"), "Updated");
        if (out) draw(out, await api("GET", "/admin/get-links").catch(() => null));
      } });
      main.replaceChildren(...head(`${r.city.name} growth`, "The number that matters: people who come back every week, not downloads. Active = signed in and watched, liked, posted or sent a message that week (Monday to Sunday, UTC). Came back % = of last week's active people, how many were active again."),
        el("div", { class: "card" },
          el("div", { text: `${num(r.members.city)} accounts in ${r.city.name} (Home Ground or profile city) · ${num(r.members.country)} in ${r.segments[1].name}` }),
          el("div", { class: "small muted", text: `Updated ${r.generated_at} UTC` }), again),
        ...r.segments.map(seg), linkCard, creators);
    };
    const [rep, links] = await Promise.all([api("GET", "/admin/city-report?city=kampala"), api("GET", "/admin/get-links").catch(() => null)]);
    draw(rep, links);
  },

  async storage(main) {
    const lookup = el("input", { type: "text", maxlength: 32, placeholder: "Cloudflare video ID (32 characters)", "aria-label": "Cloudflare video ID" });
    const result = el("div", {});
    const find = el("button", { class: "btn", text: "Find uploader", onclick: async (e) => {
      const uid = lookup.value.trim().toLowerCase();
      if (!/^[a-f0-9]{32}$/.test(uid)) { toast("Enter the 32-character Cloudflare video ID"); return; }
      const r = await act(e.target, () => api("GET", `/admin/video-lookup?stream_uid=${encodeURIComponent(uid)}`));
      if (!r) return;
      result.replaceChildren(
        el("p", { text: r.upload ? `Upload: ${when(r.upload.at)} · ${r.upload.platform || "unknown platform"}${r.upload.posted_at ? " · reached posting" : ""}` : "No retained upload history (history expires after 30 days)." }),
        ...r.accounts.map((u) => el("div", { class: "card" },
          el("strong", { text: `@${u.username || "unknown"} · ${u.display_name || ""}` }),
          el("p", { text: `Account ID: ${u.id} · ${u.active === null ? "account unavailable" : u.active ? "active" : "inactive"}` }),
          el("p", { text: `Matched by: ${u.matched_by.join(", ")}` }))),
        ...r.posts.map((p) => el("p", { text: `Post ${p.id} · ${p.active ? "active" : "inactive"}${p.deleted_at ? ` · deleted ${when(p.deleted_at)} · by ${p.deleted_by || "unknown"} · reason: ${p.reason}` : ""}` })),
        ...(!r.accounts.length ? [el("p", { text: "No matching uploader found in retained records." })] : []));
    } });
    const lookupCard = el("div", { class: "card" }, el("h3", { text: "Find a video's uploader" }),
      el("p", { text: "Read-only lookup across upload history and post records, including deleted posts. No video playback." }),
      el("div", { class: "row" }, lookup, find), result);
    const draw = async (r) => {
      const items = r.items || [];
      const mins = (sec) => `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
      const scan = el("button", { class: "btn", text: r.scanned_at ? "Check again" : "Check Cloudflare", onclick: async (e) => {
        const out = await act(e.target, () => api("POST", "/admin/stream-storage/scan"), "Checked");
        if (out) draw(out);
      } });
      const del = el("button", { class: "btn danger", text: `Delete these ${num(items.length)} videos`, disabled: !items.length, onclick: async (e) => {
        if (!(await confirmBox("Delete from Cloudflare?", `${num(items.length)} videos (${num(r.unused_minutes)} minutes) that no post, draft or upload in progress uses. This can't be undone. Each one is checked against the posts again first.`, "Delete", true))) return;
        const out = await act(e.target, () => api("POST", "/admin/stream-storage/delete", { uids: items.map((x) => x.uid), confirm: true }), "Deleted");
        if (out) draw(await api("GET", "/admin/stream-storage"));
      } });
      const table = items.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Uploaded", "Length", "State", "Name", ""].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...items.slice(0, 500).map((x) => el("tr", {}, el("td", { text: (x.created || "").slice(0, 10) }), el("td", { text: mins(x.seconds || 0) }),
          el("td", { text: x.state || "" }), el("td", { class: "small", text: x.name || "" }),
          el("td", {}, x.thumbnail ? el("a", { href: x.thumbnail, target: "_blank", rel: "noopener", text: "picture" }) : null)))))
        : el("div", { class: "empty", text: r.scanned_at ? "Nothing to clean up." : "Not checked yet." });
      main.replaceChildren(lookupCard, ...head("Video storage", "Cloudflare charges for every stored minute every month. These are videos in Cloudflare that no post, draft or upload in progress uses, at least 7 days old. Look through them, then delete."),
        el("div", { class: "card" },
          r.scanned_at ? el("div", { text: `${num(r.videos)} videos (${num(r.minutes)} minutes) in Cloudflare · ${num(r.unused)} unused (${num(r.unused_minutes)} minutes)` }) : null,
          r.scanned_at ? el("div", { class: "small muted", text: `Checked ${String(r.scanned_at).slice(0, 16).replace("T", " ")} UTC` }) : null,
          el("div", { class: "row", style: "gap: 8px; margin-top: 8px;" }, scan, del)),
        el("div", { class: "card" }, table, items.length > 500 ? el("div", { class: "small muted", text: `Showing the first 500 of ${num(items.length)}.` }) : null));
    };
    draw(await api("GET", "/admin/stream-storage"));
  },

  async log(main) {
    const rows = await api("GET", "/admin/log?limit=200");
    const describe = (r) => {
      const d = r.detail || {};
      switch (r.action) {
        case "feature": return `Turned ${(FEATURES[d.key] || [d.key])[0]} ${d.on ? "on" : "off"}`;
        case "features_all_off": return "Turned every feature off";
        case "upload_invites": return `Invited ${d.invited} creators to post a failed video again`;
        case "stream_cleanup": return `Deleted ${d.deleted} unused videos from Cloudflare (${d.minutes} minutes)`;
        case "review_prompt": return `Ask for ratings on ${d.platform}: ${d.on ? "on" : "off"}`;
        case "app_version": return d.to && d.to !== "0.0.0" ? `Force update: ${d.platform} must be ${d.to} or newer` : `Force update off for ${d.platform}`;
        case "pool": return `Set the ${d.month} pool: ${money(d.pool_usd)}`;
        case "distribute": return `Shared out ${d.month}: ${money(d.paid_usd)} to ${d.creators} creators`;
        case "payout_approve": return `Marked a ${money(d.usd)} payout as paid`;
        case "payout_reject": return `Rejected a ${money(d.usd)} payout`;
        case "not_original": return "Marked a post as not original";
        case "original_again": return "Cleared a post's not-original mark";
        case "challenge_create": return `Created #${d.hashtag}`;
        case "feed_card_create": return `Created feed card "${d.title}"`;
        case "feed_card_edit": return `Edited feed card "${d.title}"`;
        case "feed_card_end": return `Ended a feed card`;
        case "feed_card_settings": return `Changed how often feed cards show`;
        case "challenge_end": return `Ended #${d.hashtag}`;
        case "phone_post_delete": return `Deleted post ${d.post} · creator ${d.user} · reason: ${d.reason === "not_supplied" ? "not supplied by app" : d.reason}`;
        case "moderation_restore": return "Restored a reported post";
        case "moderation_remove": return "Removed a reported post";
        case "flyer_create": return `Made a flyer: ${d.business}`;
        case "flyer_update": return `Changed the flyer: ${d.business}`;
        case "flyer_active": return d.on ? "Resumed a flyer" : "Paused a flyer";
        default: return r.action;
      }
    };
    main.replaceChildren(...head("Activity log", "Everything done on this page, newest first."),
      el("div", { class: "card" }, rows.length ? el("table", {}, el("tbody", {}, ...rows.map((r) => el("tr", {},
        el("td", { class: "small muted", style: "white-space: nowrap;", text: when(r.at) }),
        el("td", { text: describe(r) }),
        el("td", { class: "small muted", text: "@" + (r.admin.username || r.admin.id) }))))) : el("div", { class: "empty", text: "Nothing yet." })));
  },
};



// Reported chat photos and videos (2.3.78): blurred until a staff member clicks, so nobody sees a bad picture by accident.
function blurredMedia(items) {
  if (!Array.isArray(items) || !items.length) return null;
  return el("div", { class: "row", style: "gap: 6px; margin-top: 6px; flex-wrap: wrap;" }, ...items.map((it) => {
    const src = safeUrl(it.thumb || it.url);
    if (!src) return null;
    const img = el("img", { src, alt: it.type === "clip" ? "Reported video (poster)" : "Reported photo",
      style: "width: 96px; height: 96px; object-fit: cover; border-radius: 8px; filter: blur(14px); cursor: pointer;" });
    img.onclick = () => { img.style.filter = img.style.filter ? "" : "blur(14px)"; };
    const link = it.type === "clip" && safeUrl(it.url) ? el("a", { href: safeUrl(it.url), target: "_blank", rel: "noopener", class: "small", text: "Open video" }) : null;
    return el("div", { style: "display: grid; gap: 2px;" }, img, link);
  }), el("span", { class: "small muted", text: "Click a picture to see it." }));
}

// ------------------------------------------------------------ Groups: countries (Dec 2026, no build needed)
const FLAG_COLOURS = {
  UG: ["#000", "#FCDC04", "#D90000"], KE: ["#000", "#BB0000", "#006600"], NG: ["#008751", "#fff", "#008751", "v"],
  GH: ["#CE1126", "#FCD116", "#006B3F"], TZ: ["#1EB53A", "#FCD116", "#000", "#00A3DD"], RW: ["#20603D", "#FAD201", "#00A1DE"],
  SS: ["#000", "#DA121A", "#078930"], ZA: ["#007A4D", "#FFB612", "#DE3831", "#002395"], CD: ["#007FFF", "#F7D618", "#CE1021"],
  CI: ["#F77F00", "#fff", "#009E60", "v"], CM: ["#007A5E", "#CE1126", "#FCD116", "v"], SN: ["#00853F", "#FDEF42", "#E31B23", "v"],
  ET: ["#078930", "#FCDD09", "#DA121A"], AO: ["#CC092F", "#000"], HT: ["#00209F", "#D21034"], JM: ["#000", "#FED100", "#009B3A"],
  ZM: ["#198A00", "#DE2010", "#000", "#EF7D00"], ZW: ["#006400", "#FFD200", "#D40000", "#000"], MW: ["#000", "#CE1126", "#339E35"],
  MZ: ["#009A44", "#000", "#FCE100"], BW: ["#75AADB", "#000", "#75AADB"], NA: ["#003580", "#D21034", "#009543"],
  BI: ["#CE1126", "#fff", "#1EB53A"], SO: ["#4189DD", "#fff", "#4189DD"], SD: ["#D21034", "#fff", "#000"],
  ML: ["#14B53A", "#FCD116", "#CE1126", "v"], BF: ["#EF2B2D", "#009E49"], NE: ["#E05206", "#fff", "#0DB02B"],
  BJ: ["#008751", "#FCD116", "#E8112D"], TG: ["#006A4E", "#FFCE00", "#006A4E", "#FFCE00"], GN: ["#CE1126", "#FCD116", "#009460", "v"],
  SL: ["#1EB53A", "#fff", "#0072C6"], LR: ["#BF0A30", "#fff", "#002868"], GM: ["#CE1126", "#0C1C8C", "#3A7728"],
  GA: ["#009E60", "#FCD116", "#3A75C4"], CG: ["#009543", "#FBDE4A", "#DC241F"], MG: ["#fff", "#FC3D32", "#007E3A"],
  EG: ["#CE1126", "#fff", "#000"], MA: ["#C1272D", "#006233"], DZ: ["#006233", "#fff", "v"], TN: ["#E70013", "#fff"],
  TT: ["#CE1126", "#000", "#fff"], BB: ["#00267F", "#FFC726", "#00267F", "v"], BS: ["#00778B", "#FFC72C", "#00778B"],
  GB: ["#012169", "#fff", "#C8102E"], US: ["#B22234", "#fff", "#3C3B6E"], CA: ["#D80621", "#fff", "#D80621", "v"],
  FR: ["#0055A4", "#fff", "#EF4135", "v"], BE: ["#000", "#FDDA24", "#EF3340", "v"], DE: ["#000", "#DD0000", "#FFCE00"],
  IT: ["#009246", "#fff", "#CE2B37", "v"], PT: ["#006600", "#FF0000", "v"], NL: ["#AE1C28", "#fff", "#21468B"],
  IE: ["#169B62", "#fff", "#FF883E", "v"], SE: ["#006AA7", "#FECC00"], AE: ["#00732F", "#fff", "#000"], SA: ["#006C35", "#fff"],
  QA: ["#8A1538", "#fff"], AU: ["#012169", "#fff", "#E4002B"], BR: ["#009C3B", "#FFDF00", "#002776"],
};

function countryName(cc, lang) {
  try { return new Intl.DisplayNames([lang || "en"], { type: "region" }).of(cc) || cc; } catch (e) { return cc; }
}

function drawCountryPicture(cc, title) {
  const cv = document.createElement("canvas"); cv.width = cv.height = 640;
  const x = cv.getContext("2d");
  const spec = FLAG_COLOURS[cc] || ["#F08A2E", "#176C4B"];
  const vertical = spec[spec.length - 1] === "v";
  const cols = vertical ? spec.slice(0, -1) : spec;
  cols.forEach((c, i) => {
    x.fillStyle = c;
    if (vertical) x.fillRect(i * 640 / cols.length, 0, 640 / cols.length + 1, 640);
    else x.fillRect(0, i * 640 / cols.length, 640, 640 / cols.length + 1);
  });
  const g = x.createLinearGradient(0, 330, 0, 640);
  g.addColorStop(0, "rgba(15,17,17,0)"); g.addColorStop(0.45, "rgba(15,17,17,0.78)"); g.addColorStop(1, "rgba(15,17,17,0.94)");
  x.fillStyle = g; x.fillRect(0, 330, 640, 310);
  x.beginPath(); x.arc(320, 230, 118, 0, Math.PI * 2); x.fillStyle = "rgba(255,255,255,0.94)"; x.fill(); x.lineWidth = 6; x.strokeStyle = "rgba(15,17,17,0.35)"; x.stroke();
  x.fillStyle = "#0F1111"; x.textAlign = "center"; x.font = "900 112px 'Arial Black', Arial, sans-serif"; x.fillText(cc, 320, 270);
  x.fillStyle = "#fff";
  let size = 74; x.font = `900 ${size}px 'Arial Black', Arial, sans-serif`;
  while (x.measureText(title).width > 590 && size > 34) { size -= 4; x.font = `900 ${size}px 'Arial Black', Arial, sans-serif`; }
  x.fillText(title, 320, 500);
  x.font = "700 40px Arial, sans-serif"; x.globalAlpha = 0.9; x.fillText("on Wano", 320, 566); x.globalAlpha = 1;
  return cv;
}

async function uploadCanvas(cv, name) {
  const blob = await new Promise((res) => cv.toBlob(res, "image/jpeg", 0.9));
  const form = new FormData(); form.append("video", blob, name);
  let r;
  try { r = await fetch("/video/upload?isImage=true", { method: "POST", headers: { "Authorization": "Bearer " + token }, body: form }); }
  catch (e) { throw new ApiError(0, "Can't reach the server. Check your internet."); }
  const d = await r.json().catch(() => null);
  if (!r.ok || !d || !d.url) throw new ApiError(r.status, (d && d.detail) || "Picture upload failed");
  return d.url;
}

function countriesCard(main, c) {
  const box = el("div", {});
  const open = (cc) => {
    const lang = el("select", {}, ...[["en", "English"], ["fr", "French"], ["pt", "Portuguese"], ["sw", "Swahili"]].map(([k, t]) => el("option", { value: k, text: t })));
    const name = el("input", { type: "text", style: "width: 100%;" });
    const about = el("textarea", { rows: 3, style: "width: 100%;" });
    const welcome = el("textarea", { rows: 4, style: "width: 100%;" });
    const also = el("input", { type: "text", placeholder: "Other countries this group serves, e.g. CG, GA (optional)", style: "width: 100%;" });
    const pic = el("div", { style: "width: 160px; height: 160px;" });
    const fill = () => {
      const t = c.templates[lang.value], n = countryName(cc, lang.value);
      name.value = t.name.replace("{country}", n); about.value = t.about.replace(/\{country\}/g, n); welcome.value = t.welcome.replace(/\{country\}/g, n);
      draw();
    };
    const draw = () => { const cv = drawCountryPicture(cc, countryName(cc, lang.value)); cv.style.cssText = "width:160px;height:160px;border-radius:12px;"; pic.replaceChildren(cv); };
    lang.onchange = fill;
    const go = el("button", { class: "btn", text: "Make the group", onclick: async (e) => {
      if (!confirm(`Make "${name.value}" for ${countryName(cc)}, run by @WanoTeam, with this welcome pinned? Nobody sees it until the Groups switch is on.`)) return;
      const out = await act(e.target, async () => {
        const url = await uploadCanvas(pic.querySelector("canvas"), `wano-group-${cc.toLowerCase()}.jpg`);
        return api("POST", "/groups/admin/countries", { cc, name: name.value, about: about.value, welcome: welcome.value, photo: url,
          also: also.value.split(/[ ,]+/).map((x) => x.trim().toUpperCase()).filter(Boolean) });
      });
      if (out) { toast(`Made ${out.name}`); RENDER.groups(main); }
    } });
    box.replaceChildren(el("div", { class: "card", style: "margin-top: 12px; background: var(--bg-soft, #f6f6f6);" },
      el("h3", { text: `New group for ${countryName(cc)} (${cc})` }),
      el("div", { class: "row", style: "gap: 16px; align-items: flex-start;" }, pic,
        el("div", { style: "flex: 1; display: grid; gap: 8px;" },
          el("label", { class: "small", text: "Language" }), lang, el("label", { class: "small", text: "Name" }), name,
          el("label", { class: "small", text: "What the group is about" }), about,
          el("label", { class: "small", text: "Welcome message (posted by @WanoTeam and pinned)" }), welcome, also,
          el("div", { class: "row", style: "gap: 8px;" }, go, el("button", { class: "btn secondary", text: "Cancel", onclick: () => box.replaceChildren() }))))));
    fill();
  };
  const waiting = c.countries.filter((x) => !x.group), served = c.countries.filter((x) => x.group);
  return el("div", { class: "card" }, el("h3", { text: "Country groups" }),
    el("p", { class: "small muted", text: `Countries with ${c.minimum} or more Wano accounts. A new country gets its group here in about a minute, with no build: pick the language, check the words, and the picture is drawn from the flag colours. People in that country see it first under "Near you".` }),
    waiting.length ? el("table", {}, el("thead", {}, el("tr", {}, ...["Needs a group", "Accounts", ""].map((h) => el("th", { text: h })))),
      el("tbody", {}, ...waiting.map((x) => el("tr", {}, el("td", { text: `${countryName(x.cc)} (${x.cc})` }), el("td", { text: num(x.people) }),
        el("td", { style: "text-align: right;" }, el("button", { class: "btn small", text: "Make group", onclick: () => open(x.cc) }))))))
      : el("div", { class: "empty", text: "Every country with enough people has a group." }),
    box,
    el("details", { style: "margin-top: 10px;" }, el("summary", { text: `Countries with a group (${served.length})` }),
      el("table", {}, el("tbody", {}, ...served.map((x) => el("tr", {}, el("td", { text: `${countryName(x.cc)} (${x.cc})` }),
        el("td", { text: num(x.people) + " accounts" }), el("td", { text: x.group.name }), el("td", { text: num(x.group.members) + " members" })))))));
}

// ------------------------------------------------------------ Wano TV titles editor

async function apiForm(path, form) {
  let r;
  try { r = await fetch(API + path, { method: "POST", headers: { "Authorization": "Bearer " + token }, body: form }); }
  catch (e) { throw new ApiError(0, "Can't reach the server. Check your internet."); }
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok) { let m = data && data.detail; if (Array.isArray(m)) m = m.map((d) => d.msg).join("; "); throw new ApiError(r.status, m || "Upload failed (" + r.status + ")"); }
  return data;
}

// Resumable upload to Cloudflare Stream (tus), 50 MB at a time, retrying a broken chunk.
async function tusUpload(url, file, onPct) {
  const CHUNK = 50 * 1024 * 1024;
  let offset = 0, tries = 0;
  while (offset < file.size) {
    try {
      const r = await fetch(url, { method: "PATCH", headers: { "Tus-Resumable": "1.0.0", "Upload-Offset": String(offset),
        "Content-Type": "application/offset+octet-stream" }, body: file.slice(offset, offset + CHUNK) });
      if (!r.ok) throw new Error("Cloudflare said " + r.status);
      offset = Number(r.headers.get("Upload-Offset")) || Math.min(file.size, offset + CHUNK);
      tries = 0;
      onPct(Math.round(offset / file.size * 100));
    } catch (e) {
      if (++tries > 6) throw new Error("The upload kept failing: " + e.message + ". Press Upload again to retry.");
      await new Promise((ok) => setTimeout(ok, 2000 * tries));
      try {
        const h = await fetch(url, { method: "HEAD", headers: { "Tus-Resumable": "1.0.0" } });
        const o = Number(h.headers.get("Upload-Offset"));
        if (Number.isFinite(o)) offset = o;
      } catch (e2) { /* try the same chunk again */ }
    }
  }
}

function readText(file) {
  return new Promise((ok, bad) => { const fr = new FileReader(); fr.onload = () => ok(String(fr.result || "")); fr.onerror = () => bad(new Error("Couldn't read the file")); fr.readAsText(file); });
}

function stripRulesCard(rules, done) {
  const LABELS = [["after_portion", "Show after this share of a video (0-1)", 0.05], ["min_posts", "Not in the first … posts", 1], ["gap_posts", "Posts between two strips", 1],
    ["max_per_session", "Most per session", 1], ["show_seconds", "Seconds on screen", 1], ["closes_per_week", "Closes before it stops for a week", 1]];
  const inputs = {};
  return el("div", { class: "card" }, el("h3", { text: "Change the rules" }),
    el("p", { class: "small muted", text: "Takes effect the next time each app opens. No app update needed." }),
    el("div", { class: "two" }, ...LABELS.map(([k, label, step]) => { inputs[k] = el("input", { type: "number", step, value: rules[k] }); return el("label", { class: "field" }, el("span", { text: label }), inputs[k]); })),
    el("button", { class: "btn", text: "Save rules", onclick: async (e) => {
      const body = {};
      for (const [k] of LABELS) body[k] = k === "after_portion" ? Number(inputs[k].value) : Math.round(Number(inputs[k].value));
      if (await act(e.target, () => api("POST", "/admin/tv/strip-rules", body), "Rules saved")) done();
    } }));
}

async function tvEditor(main, box, id) {
  const t = id ? await api("GET", `/admin/tv/titles/${id}`) : { type: "movie", status: "hidden", genres: [], credits: { distributor: "Wano TV", cast: [], people: [] }, trailer: {}, captions: [], seasons: [], problems: [], clips: [] };
  const reload = () => tvEditor(main, box, t.id);
  const inp = (v, attrs) => { const i = el("input", { type: "text", ...(attrs || {}) }); i.value = v === undefined || v === null ? "" : v; return i; };
  const area = (v, rows) => { const a = el("textarea", { rows: rows || 3 }); a.value = v || ""; return a; };
  const f = {
    title: inp(t.title, { maxlength: 120 }), slug: inp(t.slug, { maxlength: 80, placeholder: "e.g. one-field (the web address)" }),
    type: el("select", {}, el("option", { value: "movie", text: "Film", selected: t.type !== "series" }), el("option", { value: "series", text: "Series", selected: t.type === "series" })),
    genres: inp((t.genres || []).join(", "), { placeholder: "Documentary, Drama" }), year: inp(t.year || new Date().getFullYear(), { type: "number" }),
    release_date: inp(t.release_date ? String(t.release_date).slice(0, 10) : "", { type: "date" }), duration_minutes: inp(t.duration_minutes || 0, { type: "number" }),
    age_rating: el("select", {}, el("option", { value: "", text: "Pick a rating…" }), ...["All", "7+", "13+", "16+", "18+"].map((x) => el("option", { value: x, text: x === "All" ? "All ages" : x, selected: t.age_rating === x }))),
    owner_name: inp(t.owner_name, { maxlength: 120, placeholder: "Filmmaker or company" }),
    owner_email: inp(t.owner_email, { maxlength: 200, type: "email", placeholder: "owner@example.com" }),
    submission_ref: inp(t.submission_ref, { maxlength: 12, placeholder: "WTV-000123 (if it came through the submit form)" }),
    description: inp(t.description, { maxlength: 300, placeholder: "One line" }),
    synopsis: area(t.synopsis, 5), poster: inp(t.poster), backdrop: inp(t.backdrop), thumb: inp((t.trailer || {}).thumbnail),
    trailer: inp((t.trailer || {}).video_url, { placeholder: "https://… (public trailer link)" }), trailer_s: inp((t.trailer || {}).duration_seconds || 0, { type: "number" }),
    director: inp((t.credits || {}).director), cast: inp(((t.credits || {}).cast || []).join(", ")), production: inp((t.credits || {}).production),
    distributor: inp((t.credits || {}).distributor || "Wano TV"),
    people: area(((t.credits || {}).people || []).map((p) => [p.name, p.role, p.username ? "@" + p.username : ""].filter(Boolean).join(" | ")).join("\n"), 4),
    video_url: inp(t.cf_uid ? "" : t.video_url, { placeholder: t.cf_uid ? "Film uploaded to Cloudflare (paste a Spaces link to replace it)" : "https://…/wano-tv/<folder>/master.m3u8" }),
    countries: inp((t.countries || []).join(", "), { placeholder: "ng, ke (2-letter country codes)" }),
    languages: inp((t.languages || []).join(", "), { placeholder: "en, fr, sw (2-letter language codes)" }),
    clips_allowed: el("input", { type: "checkbox" }),
    featured: el("input", { type: "checkbox" }), popularity: inp(t.popularity || 0, { type: "number" }), coming_at: inp(t.coming_at || "", { type: "date" }), premiere_at: inp(t.premiere_at ? new Date(t.premiere_at).toISOString().slice(0,16) : "", { type: "datetime-local" }),
  };
  f.featured.checked = !!t.featured;
  f.clips_allowed.checked = !!t.clips_allowed;
  const field = (label, node, hint) => el("label", { class: "field" }, el("span", { text: label }), node, hint ? el("div", { class: "small muted", text: hint }) : null);
  const picture = (label, input) => {
    const file = el("input", { type: "file", accept: ".jpg,.jpeg,.png,.webp" });
    file.onchange = async () => {
      if (!t.id) { toast("Save the title first, then add pictures", true); return; }
      const fd = new FormData(); fd.append("file", file.files[0]);
      const out = await act(null, () => apiForm(`/admin/tv/titles/${t.id}/art-file`, fd), "Uploaded: press Save");
      if (out) input.value = out.url;
    };
    return field(label, el("div", {}, input, el("div", { style: "margin-top: 4px;" }, file)));
  };
  const body = () => ({
    slug: f.slug.value.trim(), title: f.title.value.trim(), type: f.type.value,
    genres: f.genres.value.split(",").map((g) => g.trim()).filter(Boolean), year: Number(f.year.value) || 0,
    release_date: f.release_date.value || null, duration_minutes: Number(f.duration_minutes.value) || 0, age_rating: f.age_rating.value,
    owner_name: f.owner_name.value.trim(), owner_email: f.owner_email.value.trim(), submission_ref: f.submission_ref.value.trim().toUpperCase(),
    description: f.description.value.trim(), synopsis: f.synopsis.value.trim(), poster: f.poster.value.trim(), backdrop: f.backdrop.value.trim(),
    trailer: { thumbnail: f.thumb.value.trim(), video_url: f.trailer.value.trim(), duration_seconds: Number(f.trailer_s.value) || 0 },
    credits: { director: f.director.value.trim(), production: f.production.value.trim(), distributor: f.distributor.value.trim(),
      cast: f.cast.value.split(",").map((c) => c.trim()).filter(Boolean),
      people: f.people.value.split("\n").map((l) => l.split("|").map((x) => x.trim())).filter((p) => p[0] && p[1])
        .map((p) => ({ name: p[0], role: p[1], username: (p[2] || "").replace(/^@/, "") })) },
    video_url: f.video_url.value.trim() || (t.cf_uid ? t.video_url : ""), featured: f.featured.checked,
    popularity: Number(f.popularity.value) || 0, coming_at: f.coming_at.value || null, premiere_at: f.premiere_at.value ? f.premiere_at.value + ":00Z" : null,
    countries: f.countries.value.split(",").map((c) => c.trim().toLowerCase()).filter(Boolean),
    languages: f.languages.value.split(",").map((c) => c.trim().toLowerCase()).filter(Boolean),
    clips_allowed: f.clips_allowed.checked,
  });
  const save = el("button", { class: "btn", text: t.id ? "Save" : "Create (Hidden)", onclick: async (e) => {
    const out = await act(e.target, () => t.id ? api("PUT", `/admin/tv/titles/${t.id}`, body()) : api("POST", "/admin/tv/titles", body()), "Saved");
    if (out) RENDER.tvtitles(main, out.id);
  } });

  const sections = [];
  if (t.id) {
    // Status
    const statusBtn = (s, label) => el("button", { class: "btn small " + (t.status === s ? "" : "secondary"), text: label, disabled: t.status === s, onclick: async (e) => {
      const yes = s !== "live" || await confirmBox(`Make "${t.title}" live?`, "It shows in the app for everyone straight away." + (t.status === "coming_soon" ? " Everyone who tapped Remind me gets a notification." : ""), "Go live");
      if (yes && await act(e.target, () => api("POST", `/admin/tv/titles/${t.id}/status`, { status: s }), "Done")) RENDER.tvtitles(main, t.id);
    } });
    const notify = el("button", { class: "btn small secondary", text: t.notified_at ? "Everyone was told " + when(t.notified_at) : "Tell everyone (push)", disabled: !!t.notified_at || t.status !== "live", onclick: async (e) => {
      if (await confirmBox("Send \"New on Wano TV\" to everyone?", `Everyone with notifications on gets "New on Wano TV: ${t.title}" (not people in their night hours, and not under-age accounts for rated titles). This can only be done once per title.`, "Send"))
        if (await act(e.target, () => api("POST", `/admin/tv/titles/${t.id}/notify`), "Sending")) reload();
    } });
    sections.push(el("div", { class: "card" }, el("h3", { text: "Status" }),
      el("div", { class: "row", style: "gap: 8px; flex-wrap: wrap;" }, statusBtn("live", "Live"), statusBtn("coming_soon", "Coming soon"), statusBtn("hidden", "Hidden"), notify),
      tvWaitingForPremiere(t) ? el("p", {class:"small muted",text:"Scheduled: episodes unlock automatically at their release times."}) : t.problems.length ? el("ul", { class: "small", style: "color: #b42318; margin-top: 10px;" }, ...t.problems.map((p) => el("li", { text: p }))) : el("p", { class: "small muted", text: "Ready: the app can show this title." })));

    sections.push(filmCard(t, null, reload));
    sections.push(trailerCard(t, reload));

    if (t.type === "series") sections.push(episodesCard(t, reload));
    else sections.push(partsCard(t));
    sections.push(storyCard(t, reload));

    // Clips in the feed
    const vid = el("input", { type: "text", placeholder: "Post link, e.g. https://wanoafrica.com/v/…" });
    sections.push(el("div", { class: "card" }, el("h3", { text: "Clips in the feed" }),
      el("p", { class: "small muted", text: "Feed posts from this title. With the \"Clips: Watch the full film\" switch on, they show a button that opens the title." }),
      ...(t.clips || []).map((c) => el("div", { class: "row space small", style: "padding: 4px 0;" }, el("a", { href: postLink(c), target: "_blank", rel: "noopener", text: c }),
        el("button", { class: "btn small secondary", text: "Remove", onclick: async (e) => { if (await act(e.target, () => api("DELETE", `/admin/tv/clips/${c}`), "Removed")) reload(); } }))),
      el("div", { class: "row", style: "gap: 8px; margin-top: 8px;" }, vid, el("button", { class: "btn small", text: "Link post", onclick: async (e) => {
        if (vid.value.trim() && await act(e.target, () => api("POST", `/admin/tv/titles/${t.id}/clips`, { video: vid.value.trim() }), "Linked")) reload();
      } }))));
  }

  box.replaceChildren(el("div", { class: "card" }, el("h3", { text: t.id ? `Edit: ${t.title}` : "New title" }),
    el("div", { class: "two" },
      el("div", {}, field("Title", f.title), field("Web address (slug)", f.slug, "wanoafrica.com/tv/<this>. Lower case and dashes."),
        field("Kind", f.type), field("Genres", f.genres, "Comma separated. Not \"Series\" or \"Film\"."),
        el("div", { class: "row", style: "gap: 8px;" }, field("Year", f.year), field("Release date", f.release_date), field("Minutes", f.duration_minutes), field("Rating", f.age_rating)),
        field("Owner's email (monthly report)", f.owner_email, "Wano posts the film; the owner never uploads. They get last month's numbers here on the 1st of every month. Needed before Live."),
        field("Owner's name", f.owner_name), field("Submission reference", f.submission_ref, "Fills the owner's email from their submission if you leave it empty."),
        field("One-line description", f.description), field("Story (synopsis)", f.synopsis),
        field("Coming soon date (optional)", f.coming_at, "Shown on the Coming soon row."),
        field("Automatic premiere (UTC)", f.premiere_at, "Set the title to Coming soon and it goes Live by itself at this time, if nothing is missing. 19:00 Nigeria = 18:00 UTC, 19:00 South Africa = 17:00 UTC, 19:00 Tanzania = 16:00 UTC. Series: only ready, released episodes become playable. Films: needs the tv_film_premiere switch on."),
        el("label", { class: "row", style: "gap: 8px; margin: 8px 0;" }, f.featured, el("span", { text: "Featured (top of Wano TV)" })), field("Popularity boost (0-1000)", f.popularity),
        field("Countries", f.countries, "Where the film is from: ng Nigeria, ke Kenya, ug Uganda, tz Tanzania, cm Cameroon, gh Ghana, za South Africa, jm Jamaica…"),
        field("Languages", f.languages, "What's spoken: en English, fr French, sw Swahili, yo Yoruba, ha Hausa, ig Igbo, am Amharic, zu Zulu…"),
        el("label", { class: "row", style: "gap: 8px; margin: 8px 0;" }, f.clips_allowed, el("span", { text: "Viewers may post clips (Clip it): only if the licence allows" }))),
      el("div", {}, picture("Poster (portrait)", f.poster), picture("Landscape picture", f.backdrop), picture("Trailer picture", f.thumb),
        field("Trailer link", f.trailer), field("Trailer length (seconds)", f.trailer_s),
        field("Director", f.director), field("Cast", f.cast, "Comma separated"), field("Production", f.production), field("Distributor", f.distributor),
        field("Credits with Wano profiles", f.people, "One per line: Name | Role | @username (the @username links their Wano profile)"),
        t.type === "series" ? null : field("Film on Spaces (optional)", f.video_url, "Or upload the film below, after saving."))),
    save), ...sections);
  box.scrollIntoView({ behavior: "smooth" });
}

// tv_parts: the film as episodes (time ranges of the same file).
function partsCard(t) {
  const fmt = (sec) => { sec = Math.round(Number(sec) || 0); const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s2 = sec % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s2).padStart(2, "0"); };
  const parse = (txt) => { const p = String(txt).trim().split(":").map(Number); if (p.some((x) => !Number.isFinite(x))) return NaN;
    return p.reduce((a, b) => a * 60 + b, 0); };
  const list = el("div", {});
  const status = el("p", { class: "small muted", text: "" });
  let rows = [];
  const draw = (parts) => {
    const box = (v, attrs) => { const i = el("input", { type: "text", ...attrs }); i.value = v; return i; };
    rows = parts.map((p) => ({ title: box(p.title || "", { maxlength: 80, placeholder: "Episode title (optional)" }),
      start: box(fmt(p.start), { style: "width: 80px;" }), end: box(fmt(p.end), { style: "width: 80px;" }) }));
    list.replaceChildren(...rows.map((r, i) => el("div", { class: "row", style: "gap: 6px; margin: 4px 0; align-items: center;" },
      el("span", { class: "small", text: `${i + 1}.` }), r.start, el("span", { text: "to" }), r.end, r.title,
      el("button", { class: "btn small secondary", text: "×", onclick: () => { const c = collect(); c.splice(i, 1); draw(c); } }))));
  };
  const collect = () => rows.map((r) => ({ start: parse(r.start.value), end: parse(r.end.value), title: r.title.value.trim() }));
  const load = async () => {
    const r = await api("GET", `/admin/tv/titles/${t.id}/parts`);
    const p = r.proposal || {};
    if (p.state === "running") { status.textContent = "Looking for good places to cut… (a few minutes; this page checks again)"; setTimeout(load, 15000); }
    else if (p.state === "failed") status.textContent = "Couldn't propose: " + (p.error || "unknown") + ". You can still type the episodes.";
    else if (p.state === "done") status.textContent = (p.parts || []).length ? `Proposed from ${(p.used || []).join(", ") || "even lengths"}. Check each cut (play the film at those times), adjust, then Save.` : (p.note || "No proposal.");
    draw(r.parts && r.parts.length ? r.parts : (p.parts || []));
  };
  const card = el("div", { class: "card" }, el("h3", { text: "Episodes from one film" }),
    el("p", { class: "small muted", text: "Watch as episodes, or as the full film. Each episode is a time range of this same film (nothing is copied). Cut where the story turns; 8-15 minutes works well on phones. Nothing shows in the app until you Save (and the \"episodes from one film\" switch is on). Agree it with the filmmaker first." }),
    status, list,
    el("div", { class: "row", style: "gap: 8px; margin-top: 8px; flex-wrap: wrap;" },
      el("button", { class: "btn small secondary", text: "Propose episodes", onclick: async (e) => { if (await act(e.target, () => api("POST", `/admin/tv/titles/${t.id}/parts/propose`), "Started")) load(); } }),
      el("button", { class: "btn small secondary", text: "+ Episode", onclick: () => { const c = collect(); const last = c[c.length - 1]; c.push({ start: last ? last.end : 0, end: (last ? last.end : 0) + 600, title: "" }); draw(c); } }),
      el("button", { class: "btn small", text: "Save episodes", onclick: async (e) => { if (await act(e.target, () => api("PUT", `/admin/tv/titles/${t.id}/parts`, { parts: collect() }), "Saved")) load(); } }),
      el("button", { class: "btn small ghost-danger", text: "Remove episodes", onclick: async (e) => { if (await act(e.target, () => api("PUT", `/admin/tv/titles/${t.id}/parts`, { parts: [] }), "Removed")) load(); } })));
  load().catch(() => {});
  return card;
}

// tv_story: Finish the Story.
function storyCard(t, reload) {
  const st = t.story || {};
  const ch = el("input", { type: "text", maxlength: 40, placeholder: "Challenge ID (Admin > Challenges)" }); ch.value = st.challenge_id || "";
  const win = el("input", { type: "text", maxlength: 40, placeholder: "Winning post ID (optional, 18+ only)" }); win.value = st.winner_video_id || "";
  return el("div", { class: "card" }, el("h3", { text: "Finish the Story" }),
    el("p", { class: "small muted", text: "Link a challenge whose hashtag asks fans to post what happens next. The title then shows \"The next episode is yours\" while the challenge is live. When you pick a winner (must be 18+), add the post here: the title shows a winner banner. Entry rules must say Wano may use the winning video." }),
    el("div", { class: "row", style: "gap: 8px; flex-wrap: wrap;" }, ch, win,
      el("button", { class: "btn small", text: "Save", onclick: async (e) => { if (await act(e.target, () => api("PUT", `/admin/tv/titles/${t.id}/story`, { challenge_id: ch.value.trim() || null, winner_video_id: win.value.trim() || null }), "Saved")) reload(); } })));
}

// tv_trailer_upload: the trailer straight to Cloudflare. It becomes the trailer only
// once Cloudflare says it's ready (Check trailer), so nothing broken ever shows.
function trailerCard(t, reload) {
  const tr = t.trailer || {};
  const has = String(tr.video_url || "").startsWith("https://");
  const status = el("div", { class: "small muted" });
  const what = t.trailer_cf_uid ? "New trailer on Cloudflare: processing (press Check trailer)" : has ? `Trailer: ✓ (${tr.duration_seconds || "?"} s)` : "No trailer yet: viewers can't sample this title before watching";
  const file = el("input", { type: "file", accept: "video/*,.mp4,.mov" });
  const upload = el("button", { class: "btn small", text: "Upload trailer to Cloudflare", onclick: async (e) => {
    const fl = file.files[0];
    if (!fl) { toast("Pick the trailer file first", true); return; }
    e.target.disabled = true;
    try {
      const up = await api("POST", `/admin/tv/titles/${t.id}/trailer`, { filename: fl.name, size: fl.size });
      await tusUpload(up.upload_url, fl, (p) => { status.textContent = `Uploading the trailer… ${p}% (keep this tab open)`; });
      status.textContent = "Uploaded. Cloudflare is preparing it: press Check trailer in a minute or two.";
      toast("Trailer uploaded"); reload();
    } catch (err) { status.textContent = ""; toast(err.message, true); }
    finally { e.target.disabled = false; }
  } });
  const check = t.trailer_cf_uid ? el("button", { class: "btn small secondary", text: "Check trailer", onclick: async (e) => {
    const out = await act(e.target, () => api("POST", `/admin/tv/titles/${t.id}/trailer/check`));
    if (out) { toast(out.ready ? `Trailer ready (${out.duration_seconds || "?"} s) and added` : out.error ? `Cloudflare: ${out.error}` : `Still processing${out.pct ? " (" + out.pct + "%)" : ""}`); if (out.ready) reload(); }
  } }) : null;
  return el("div", { class: "card" }, el("h3", { text: "Trailer" }),
    el("p", { class: has ? "small muted" : "small", style: has ? "" : "color: var(--danger, #b42318);", text: what }),
    el("div", { class: "row", style: "gap: 8px; flex-wrap: wrap;" }, file, upload, check), status,
    el("p", { class: "small muted", text: "Needs the tv_trailer_upload switch. The trailer link and length fill in by themselves once it's ready. It stays public, like trailers always are." }));
}

// Film, subtitles and offline copy, for a title (ep = null) or one episode.
function filmCard(t, ep, reload) {
  const src = ep || t;
  const q = ep ? `?episode=${ep.id}` : "";
  const status = el("div", { class: "small muted" });
  const what = src.cf_uid ? (src.cf_ready ? "Film on Cloudflare: ready" : "Film on Cloudflare: processing (press Check)") : src.video_url ? "Film on Spaces" : "No film yet";
  const file = el("input", { type: "file", accept: "video/*,.mp4,.mov,.mkv" });
  const upload = el("button", { class: "btn small", text: "Upload film to Cloudflare", onclick: async (e) => {
    const fl = file.files[0];
    if (!fl) { toast("Pick the film file first", true); return; }
    e.target.disabled = true;
    try {
      const up = await api("POST", `/admin/tv/titles/${t.id}/film${q}`, { filename: fl.name, size: fl.size });
      await tusUpload(up.upload_url, fl, (p) => { status.textContent = `Uploading… ${p}% (keep this tab open)`; });
      status.textContent = "Uploaded. Cloudflare is preparing it: press Check in a few minutes.";
      toast("Film uploaded");
    } catch (err) { status.textContent = ""; toast(err.message, true); }
    finally { e.target.disabled = false; }
  } });
  const check = src.cf_uid || src.download_cf_uid ? el("button", { class: "btn small secondary", text: "Check film", onclick: async (e) => {
    const out = await act(e.target, () => api("POST", `/admin/tv/titles/${t.id}/film/check${q}`));
    if (out) { toast(out.ready === null ? (out.download && out.download.ready ? "Offline copy ready" : "Offline copy still processing") : out.ready ? "Ready to play" : `Still processing${out.pct ? " (" + out.pct + "%)" : ""}`); reload(); }
  } }) : null;
  const offFile = el("input", { type: "file", accept: ".mp4,.mov" });
  const offline = el("button", { class: "btn small secondary", text: src.download_ready ? "Offline copy ✓" : "Make offline copy", onclick: async (e) => {
    if (src.cf_uid) {
      const out = await act(e.target, () => api("POST", `/admin/tv/titles/${t.id}/offline${q}`, { filename: "" }));
      if (out) { toast(out.ready ? "Offline copy ready" : "Cloudflare is making it: press Check film later"); reload(); }
      return;
    }
    const fl = offFile.files[0];
    if (!fl) { toast("Pick an MP4 of the film first (720p is plenty)", true); return; }
    e.target.disabled = true;
    try {
      const up = await api("POST", `/admin/tv/titles/${t.id}/offline${q}`, { filename: fl.name, size: fl.size });
      await tusUpload(up.upload_url, fl, (p) => { status.textContent = `Uploading the offline copy… ${p}%`; });
      status.textContent = "Uploaded. Press Check film in a few minutes to finish it."; toast("Offline copy uploaded"); reload();
    } catch (err) { status.textContent = ""; toast(err.message, true); }
    finally { e.target.disabled = false; }
  } });
  const lang = el("input", { type: "text", placeholder: "Language code: en, fr, sw, lg", maxlength: 12, style: "width: 170px;" });
  const label = el("input", { type: "text", placeholder: "Label: English", maxlength: 40, style: "width: 150px;" });
  const subs = el("input", { type: "file", accept: ".srt,.vtt" });
  const addSubs = el("button", { class: "btn small secondary", text: "Add subtitles", onclick: async (e) => {
    if (!subs.files[0] || !lang.value.trim()) { toast("Pick the .srt/.vtt file and type the language code", true); return; }
    const text = await readText(subs.files[0]);
    if (await act(e.target, () => api("POST", `/admin/tv/titles/${t.id}/captions${q}`, { language: lang.value.trim().toLowerCase(), label: label.value.trim(), text }), "Subtitles added")) reload();
  } });
  return el("div", { class: ep ? "" : "card", style: ep ? "border-top: 1px solid var(--border); padding-top: 10px; margin-top: 10px;" : "" },
    ep ? el("div", { style: "font-weight: 600;", text: `Episode ${ep.number}: film and subtitles` }) : el("h3", { text: "Film" }),
    el("p", { class: "small", text: what }),
    t.type === "series" && !ep ? el("p", { class: "small muted", text: "A series plays its episodes: add the films in Episodes below." }) :
      el("div", {},
        el("div", { class: "row", style: "gap: 8px; flex-wrap: wrap;" }, file, upload, check), status,
        el("div", { class: "small", style: "margin-top: 10px;" }, "Subtitles: ", (src.captions || []).length ? null : "none",
          ...(src.captions || []).map((c) => el("span", { style: "margin-right: 10px;" }, `${c.label} (${c.language}) `,
            el("button", { class: "btn small secondary", text: "×", onclick: async (e) => { if (await act(e.target, () => api("DELETE", `/admin/tv/titles/${t.id}/captions/${c.language}${q}`), "Removed")) reload(); } })))),
        el("div", { class: "row", style: "gap: 8px; flex-wrap: wrap; margin-top: 6px;" }, lang, label, subs, addSubs),
        el("div", { class: "row", style: "gap: 8px; flex-wrap: wrap; margin-top: 10px;" }, src.cf_uid ? null : offFile, offline,
          el("span", { class: "small muted", text: "For Download to watch later (Downloads switch)." }))));
}

function episodesCard(t, reload) {
  const eps = (t.seasons || []).flatMap((s) => s.episodes || []);
  const sea = el("input", { type: "number", value: 1, style: "width: 70px;" });
  const no = el("input", { type: "number", value: (eps.length ? Math.max(...eps.map((e) => e.number)) + 1 : 1), style: "width: 70px;" });
  const ti = el("input", { type: "text", placeholder: "Episode title", maxlength: 120 });
  const mins = el("input", { type: "number", placeholder: "Minutes", style: "width: 90px;" });
  const syn = el("textarea", { rows: 2, placeholder: "What happens (optional)" });
  const link = el("input", { type: "text", placeholder: "Film on Spaces (optional): https://…/wano-tv/<this title's folder>/…/master.m3u8" });
  const thumb = el("input", { type: "text", placeholder: "Episode picture link (optional)" });
  const publish = el("input", { type: "datetime-local" });
  const enabled = el("input", { type: "checkbox" });
  const pic = el("input", { type: "file", accept: ".jpg,.jpeg,.png,.webp" });
  pic.onchange = async () => { const fd = new FormData(); fd.append("file", pic.files[0]); const out = await act(null, () => apiForm(`/admin/tv/titles/${t.id}/art-file`, fd), "Picture uploaded"); if (out) thumb.value = out.url; };
  const fill = (e) => { publish.value = e.publish_at ? new Date(e.publish_at).toISOString().slice(0,16) : ""; enabled.checked = e.is_published !== false; sea.value = e.season; no.value = e.number; ti.value = e.title; mins.value = e.duration_minutes || ""; syn.value = e.synopsis || ""; link.value = e.cf_uid ? "" : (e.video_url || ""); thumb.value = e.thumbnail || ""; ti.focus(); };
  return el("div", { class: "card" }, el("h3", { text: `Episodes (${eps.length})` }),
    ...eps.map((e) => el("div", { style: "padding: 8px 0; border-bottom: 1px solid var(--border);" },
      el("div", { class: "row space" }, el("div", {}, el("strong", { text: `S${e.season} E${e.number} · ${e.title}` }), el("span", { class: "small muted", text: ` · ${e.duration_minutes || "?"} min · ${e.is_published === false ? "Hidden" : e.publish_at ? "Unlocks " + new Date(e.publish_at).toLocaleString("en-GB", {timeZone:"Africa/Dar_es_Salaam"}) + " EAT" : "Available"}` })),
        el("div", { class: "row", style: "gap: 6px;" }, el("button", { class: "btn small secondary", text: "Edit", onclick: () => fill(e) }),
          el("button", { class: "btn small secondary", text: "Remove", onclick: async (ev) => {
            if (await confirmBox(`Remove episode ${e.number}?`, "Its film and subtitles stay in storage; only the episode is taken off the title.", "Remove", true))
              if (await act(ev.target, () => api("DELETE", `/admin/tv/titles/${t.id}/episodes/${e.id}`), "Removed")) reload();
          } }))),
      filmCard(t, e, reload))),
    el("h3", { text: "Add or change an episode", style: "margin-top: 14px;" }),
    el("div", { class: "row", style: "gap: 8px; flex-wrap: wrap;" }, el("span", { class: "small", text: "Season" }), sea, el("span", { class: "small", text: "Episode" }), no, ti, mins),
    el("label", { class: "field" }, el("span", { text: "Unlock date and time (UTC; 19:00 Tanzania = 16:00 UTC)" }), publish),
    el("label", {}, enabled, " Ready for release (otherwise kept hidden)"),
    el("div", { style: "margin-top: 6px;" }, syn), el("div", { style: "margin-top: 6px;" }, link),
    el("div", { class: "row", style: "gap: 8px; margin-top: 6px;" }, thumb, pic),
    el("button", { class: "btn small", style: "margin-top: 8px;", text: "Save episode", onclick: async (ev) => {
      const out = await act(ev.target, () => api("PUT", `/admin/tv/titles/${t.id}/episodes`, { season: Number(sea.value), number: Number(no.value), title: ti.value.trim(),
        publish_at: publish.value ? publish.value + ":00Z" : null, is_published: enabled.checked, synopsis: syn.value.trim(), duration_minutes: Number(mins.value) || 0, thumbnail: thumb.value.trim(), video_url: link.value.trim() }), "Episode saved: upload its film below it");
      if (out) reload();
    } }));
}

// ------------------------------------------------------------ pieces

function lastMonth() {
  const d = new Date(); d.setUTCDate(1); d.setUTCMonth(d.getUTCMonth() - 1);
  return d.toISOString().slice(0, 7);
}
function postLink(id) { return "https://wanoafrica.com/v/" + encodeURIComponent(id); }

// Watch a reported or hidden post inside Admin (the public page refuses hidden
// posts). Photos and stills show in a panel; a video file plays in the panel;
// a Cloudflare video opens in Cloudflare's own player in a new tab.
function watchButton(v) {
  const m = v.media || {};
  const has = m.mp4 || m.watch || (m.images || []).length || (m.frames || []).length;
  if (!has) return null;
  return el("button", { class: "btn secondary small", text: "Watch", onclick: () => showMedia(v) });
}
function showMedia(v) {
  const m = v.media || {};
  const close = () => box.remove();
  const pics = [...(m.images || []), ...(m.frames || [])].map(safeUrl).filter(Boolean);
  const mp4 = safeUrl(m.mp4);
  const watch = safeUrl(m.watch);
  const box = el("div", { style: "position: fixed; inset: 0; background: rgba(0,0,0,0.75); z-index: 1000; display: flex; align-items: center; justify-content: center; padding: 16px;", onclick: (e) => { if (e.target === box) close(); } },
    el("div", { class: "card", style: "max-width: 900px; width: 100%; max-height: 90vh; overflow: auto;" },
      el("div", { class: "row space" }, el("strong", { text: v.title || "(no title)" }), el("button", { class: "btn secondary small", text: "Close", onclick: close })),
      mp4 ? el("video", { src: mp4, controls: true, autoplay: true, playsinline: true, style: "width: 100%; max-height: 60vh; background: #000; margin-top: 8px;" }) : null,
      watch ? el("p", { class: "small", style: "margin-top: 8px;" }, el("a", { href: watch, target: "_blank", rel: "noopener noreferrer", class: "btn small", text: "Play the video (Cloudflare player, new tab)" })) : null,
      pics.length ? el("p", { class: "small muted", style: "margin-top: 8px;", text: (m.images || []).length ? "Photos and stills" : "Stills through the video" }) : null,
      pics.length ? el("div", { style: "display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 6px;" },
        ...pics.map((u) => el("a", { href: u, target: "_blank", rel: "noopener noreferrer" }, el("img", { src: u, alt: "", loading: "lazy", style: "width: 100%; border-radius: 6px; background: #111;" })))) : null));
  document.body.appendChild(box);
}
function openCreator(q) { current = "creators"; drawNav(); RENDER.creators($("main"), q); }

const METHOD = { mobile_money: "Mobile money", pix: "Pix", bank: "Bank" };

// A small box asking for one line of text (no browser prompt()).
function askText(title, hint) {
  return new Promise((resolve) => {
    const input = el("input", { type: "text", maxlength: 40, style: "width: 100%; margin-top: 8px;" });
    const box = el("div", { style: "position: fixed; inset: 0; background: rgba(0,0,0,0.4); z-index: 1000;" }, el("div", { class: "card", style: "max-width: 420px; margin: 15vh auto;" },
      el("h3", { text: title }), el("div", { class: "small muted", text: hint }), input,
      el("div", { class: "row", style: "gap: 8px; margin-top: 12px; justify-content: flex-end;" },
        el("button", { class: "btn secondary", text: "Cancel", onclick: () => { box.remove(); resolve(null); } }),
        el("button", { class: "btn", text: "Save", onclick: () => { const v = input.value.trim(); if (!/^[A-Za-z0-9.\-_/]{4,40}$/.test(v)) { toast("4-40 letters or numbers", true); return; } box.remove(); resolve(v); } }))));
    document.body.appendChild(box); input.focus();
  });
}

// A CSV of waiting mobile money payouts for one network, for its bulk-payment page.
function downloadBatch(rows, network) {
  const lines = [["number", "amount_usd", "username", "payout_id"].join(",")]
    .concat(rows.filter((p) => (p.payout_account || {}).network === network)
      .map((p) => [p.payout_account.account, p.usd.toFixed(2), p.user.username || "", p.id].join(",")));
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
  a.download = `wano-payouts-${network.replace(/\W+/g, "-").toLowerCase()}.csv`;
  a.click();
}

function payoutRow(p, state, main) {
  const a = p.payout_account || {};
  const warn = [];
  if (!p.user.account_active) warn.push("This account is banned or closed.");
  (p.warnings || []).forEach((w) => warn.push(w));
  if (p.shared_account_with.length) warn.push(`${p.shared_account_with.length} other account(s) use the same ${METHOD[a.method] || "account"}. Often one person with several accounts.`);
  return el("tr", {},
    el("td", {}, el("a", { href: "#creators", onclick: (e) => { e.preventDefault(); openCreator(p.user.id); }, text: p.user.username ? "@" + p.user.username : p.user.id }),
      el("div", { class: "small muted", text: p.user.display_name || "" }),
      ...warn.map((w) => el("div", { class: "warn", text: w }))),
    el("td", { style: "font-weight: 700;", text: money(p.usd) }),
    el("td", {}, el("div", { text: a.network ? `${METHOD[a.method] || ""} · ${a.network}` : (METHOD[a.method] || a.method || "—") }), el("div", { class: "mono", text: a.account || a.account_hint || "" }),
      el("div", { class: "small muted", text: [a.country && a.country.toUpperCase(), a.name].filter(Boolean).join(" · ") })),
    el("td", { class: "small muted", text: when(state === "requested" ? p.requested_at : p.decided_at) }),
    state === "requested" ? el("td", { style: "text-align: right; white-space: nowrap;" },
      el("button", { class: "btn small", text: "Mark as paid", onclick: async (e) => {
        const ok = await confirmBox(`Mark ${money(p.usd)} as paid?`,
          `Only press this after you've sent ${money(p.usd)} to ${METHOD[a.method] || ""} ${a.account || ""}.${warn.length ? "\n\n" + warn.join("\n") : ""}`, "Yes, I've paid");
        if (!ok) return;
        let body;
        if (a.network) {
          const ref = await askText("Transaction ID", `The ${a.network} transaction ID from the payment of ${money(p.usd)}. The creator sees it.`);
          if (!ref) return;
          body = { ref };
        }
        if (await act(e.target, () => api("POST", `/points/admin/payouts/${p.id}/approve`, body), "Marked as paid")) RENDER.payouts(main);
      }}), " ",
      el("button", { class: "btn ghost-danger small", text: "Reject", onclick: async (e) => {
        const ok = await confirmBox(`Reject this ${money(p.usd)} payout?`, "The cash goes back to the creator's balance. Nothing is sent.", "Reject", true);
        if (ok && await act(e.target, () => api("POST", `/points/admin/payouts/${p.id}/reject`), "Rejected, cash returned")) RENDER.payouts(main);
      }})) : null);
}

function creatorCard(c, main, q) {
  const u = c.user, s = c.creator_status, e = c.earnings, pts = c.points;
  const pic = safeUrl(u.profile_picture);
  const acct = c.payout_account;
  return el("div", {},
    el("div", { class: "card" }, el("div", { class: "row" },
      pic ? el("img", { src: pic, alt: "", style: "width: 52px; height: 52px; border-radius: 50%; object-fit: cover;" }) : null,
      el("div", { style: "flex: 1; min-width: 0;" },
        el("div", { style: "font-weight: 600; font-size: 17px;", text: u.display_name || u.username }),
        el("div", { class: "muted", text: `@${u.username} · ${num(u.followers_count)} followers · joined ${when(u.created_at)}` }),
        el("div", { class: "small muted", text: [u.phone_number || "no phone", u.email, u.country && u.country.toUpperCase()].filter(Boolean).join(" · ") })),
      el("span", { class: "pill " + (s.eligible ? "green" : "grey"), text: s.eligible ? "Wano Creator" : "Not a Wano Creator yet" }),
      u.is_active ? null : el("span", { class: "pill red", text: "Banned / closed" }))),
    el("div", { class: "two" },
      el("div", { class: "card" }, el("h3", { text: "Wano Creator checklist (last 28 days)" }),
        el("ul", { class: "checks" }, ...s.checks.map((ch) => el("li", {},
          el("span", { class: "dot " + (ch.ok ? "ok" : "no"), text: ch.ok ? "✓" : "✕" }),
          el("span", { text: (CHECKS[ch.key] || (() => ch.key))(ch) }))))),
      el("div", { class: "card" }, el("h3", { text: "Points and cash" }),
        el("table", {}, el("tbody", {},
          el("tr", {}, el("td", { class: "muted", text: "Points" }), el("td", { text: `${num(pts.balance)} (+${num(pts.pending)} pending)` })),
          el("tr", {}, el("td", { class: "muted", text: `Posting days ${pts.month}` }), el("td", { text: `${pts.posting_days} of ${pts.days_needed}` })),
          el("tr", {}, el("td", { class: "muted", text: "Cash" }), el("td", { text: money(e.cash_usd) })),
          el("tr", {}, el("td", { class: "muted", text: "On hold" }), el("td", { text: e.held_usd ? money(e.held_usd) + (e.held_until ? ` until ${when(e.held_until)}` : "") : "—" })),
          el("tr", {}, el("td", { class: "muted", text: "Last share" }), el("td", { text: e.last_share ? `${e.last_share.month}: ${money(e.last_share.usd)}` : "—" })),
          el("tr", {}, el("td", { class: "muted", text: "Paid to" }), el("td", { text: acct ? `${METHOD[acct.method] || acct.method} ${acct.account}` : "No payout account" })))))),
    el("div", { class: "card" }, el("h3", { text: "Recent posts" }), c.posts.length ? el("table", {}, el("tbody", {}, ...c.posts.map((p) => {
      const thumb = safeUrl(p.thumbnail);
      const marked = p.originality === "rejected";
      return el("tr", {},
        el("td", { style: "width: 56px;" }, thumb ? el("img", { class: "thumb", src: thumb, alt: "", onerror: (e) => { e.target.style.visibility = "hidden"; } }) : el("div", { class: "thumb" })),
        el("td", {}, el("div", { text: p.title || "(no title)" }),
          el("div", { class: "small muted", text: `${num(p.views)} views · ${when(p.created_at)}` }),
          el("a", { class: "small", href: postLink(p.id), target: "_blank", rel: "noopener noreferrer", text: "Open post" })),
        el("td", { style: "text-align: right;" }, marked
          ? el("div", {}, el("span", { class: "pill red", text: "Not original" }), " ",
              el("button", { class: "btn secondary small", text: "Undo", onclick: async (ev) => {
                const ok = await confirmBox("Clear the not-original mark?", "The strike goes away and the post can earn again from now. Points already taken away don't come back.", "Clear it");
                if (ok && await act(ev.target, () => api("POST", `/points/admin/videos/${p.id}/original-again`), "Cleared")) RENDER.creators(main, q);
              }}))
          : el("button", { class: "btn ghost-danger small", text: "Not original", onclick: async (ev) => {
              const ok = await confirmBox("Mark this post as not original?",
                "Use this for copied or reposted content. The post stops earning, its points are taken back (and cash already shared from them), and the creator can't be a Wano Creator for 90 days.", "Mark not original", true);
              if (ok && await act(ev.target, () => api("POST", `/points/admin/videos/${p.id}/not-original`), "Marked not original")) RENDER.creators(main, q);
            }})));
    }))) : el("div", { class: "empty", text: "No posts." })));
}

async function moderate(btn, v, action, main) {
  const ok = await confirmBox(action === "remove" ? "Remove this post?" : "Restore this post?",
    action === "remove" ? "The post is deleted for everyone." : "The post goes back up and its flags are cleared.",
    action === "remove" ? "Remove" : "Restore", action === "remove");
  if (ok && await act(btn, () => api("POST", `/reports/admin/videos/${v.id}/decision`, { action }), action === "remove" ? "Removed" : "Restored")) RENDER.moderation(main);
}

// Paired-file imports use the current admin session; no secrets in manifests.
RENDER.music = async function(main) {
  const [library, switches] = await Promise.all([api('GET', '/music/songs'), api('GET', '/admin/features')]);
  const selected = el('input', {type:'file', multiple:true, id:'music-import-files', accept:'.json,.m4a,.webp'});
  const status = el('p', {id:'music-import-status', class:'muted', text:'Choose the manifest.json and all its M4A and WebP files together.'});
  const preview = el('div', {id:'music-import-preview'});
  const results = el('div', {id:'music-import-results'});
  let batch = null, files = null;
  const upload = el('button', {class:'btn', id:'music-import-start', text:'Import music and artwork', disabled:true, onclick: async () => {
    if (!batch || !files) return;
    if (!await confirmBox('Import this music?', `${batch.tracks.length} tracks with matching artwork will be added to Wano Music. Existing imports are skipped. Existing library entries will not be replaced.`, 'Import')) return;
    upload.disabled = true; selected.disabled = true;
    let created = 0, skipped = 0, failed = 0;
    results.replaceChildren();
    for (const [i, row] of batch.tracks.entries()) {
      status.textContent = `Importing ${i + 1}/${batch.tracks.length}: ${row.title}`;
      try {
        const body = new FormData();
        body.append('manifest', JSON.stringify(row));
        body.append('audio', files.get(row.audio)); body.append('cover', files.get(row.cover));
        const response = await fetch(API + '/admin/music/import', {method:'POST', headers:{Authorization:'Bearer ' + token}, body});
        let out; try { out = await response.json(); } catch (_) { throw new Error('Upload failed (' + response.status + ')'); }
        if (!response.ok) throw new Error(typeof out.detail === 'string' ? out.detail : 'Upload failed (' + response.status + ')');
        if (out.created) created++; else skipped++;
        results.append(el('div', {class:'small', text:`${out.created ? 'Added' : 'Already imported'}: ${out.title}`}));
      } catch (e) {
        failed++;
        results.append(el('div', {class:'warn', text:`Failed: ${row.title} — ${e.message}`}));
        // Stop on error. Retrying the same batch safely skips completed songs.
        break;
      }
    }
    status.textContent = `${created} added, ${skipped} already imported, ${failed} failed. ${failed ? 'Retry the same batch after resolving the error.' : 'Audio and artwork imported.'}`;
    selected.disabled = false; upload.disabled = false;
  }});
  selected.addEventListener('change', async () => {
    batch = null; files = new Map(); upload.disabled = true; preview.replaceChildren();
    try {
      for (const f of selected.files) {
        if (files.has(f.name)) throw new Error('Duplicate filenames selected. Use the flat import package.');
        files.set(f.name, f);
      }
      const mf = files.get('manifest.json');
      if (!mf || mf.size > 2000000) throw new Error('Choose manifest.json together with the music and covers.');
      const data = JSON.parse(await mf.text());
      if (!Array.isArray(data.tracks) || !data.tracks.length || data.tracks.length > 500) throw new Error('Invalid music manifest');
      const genres = new Set(library.genres.map(g => g.id));
      for (const row of data.tracks) {
        if (typeof row.title !== 'string' || !row.title.trim() || !files.has(row.audio) || !files.has(row.cover)) throw new Error('Missing title, music or cover in the selected files.');
        if (!Array.isArray(row.genres) || !row.genres.length || row.genres.some(g => !genres.has(g))) throw new Error('A track uses an unknown genre.');
      }
      batch = data;
      status.textContent = `${data.tracks.length} tracks ready, each with artwork. ${library.songs.length} songs currently in Wano.`;
      preview.replaceChildren(el('table', {}, el('thead', {}, el('tr', {}, el('th', {text:'Title'}),el('th',{text:'Genres'}))),
        el('tbody', {}, ...data.tracks.map(row => el('tr', {}, el('td',{text:row.title}), el('td',{text:row.genres.join(', ')}))))));
      upload.disabled = !switches.music_import;
    } catch (e) {status.textContent = e.message;}
  });
  main.replaceChildren(...head('Music library', `${library.songs.length} tracks. Imports add full audio and matching album artwork to the existing music library.`),
    !switches.music_import ? el('div',{class:'warn',text:'Music imports is off. Turn it on in Feature switches to import.'}) : null,
    el('div',{class:'card'}, selected, status, upload), preview, results, musicCredits(library.songs));
};

// Artist credit: the artist's name, their Wano account, where to stream the
// song, and where its chorus starts (the app starts the song there).
const CREDIT_SITES = [['spotify','Spotify'],['apple_music','Apple Music'],['audiomack','Audiomack'],['boomplay','Boomplay'],['youtube','YouTube'],['instagram','Instagram']];
const mmss = (sec) => sec ? `${Math.floor(sec / 60)}:${String(Math.round(sec % 60)).padStart(2, '0')}` : '';
const parseMmss = (text) => {
  const t = String(text || '').trim();
  if (!t) return null;
  const m = t.match(/^(\d{1,2}):(\d{1,2})$/) || t.match(/^()(\d{1,3})$/);
  if (!m) throw new Error('Chorus start: use minutes:seconds, like 0:45');
  return (Number(m[1] || 0) * 60) + Number(m[2]);
};
function musicCredits(songs) {
  const box = el('div', {id:'music-credits'});
  const search = el('input', {type:'search', placeholder:'Find a song or artist', id:'music-credit-search'});
  const list = el('div');
  const form = el('div');
  const show = () => {
    const q = search.value.trim().toLowerCase();
    const rows = songs.filter(s => !q || `${s.title} ${s.artist || ''} ${s.artist_username || ''}`.toLowerCase().includes(q)).slice(0, 60);
    list.replaceChildren(el('table', {}, el('thead', {}, el('tr', {}, el('th',{text:'Song'}), el('th',{text:'Artist'}), el('th',{text:'Wano account'}), el('th',{text:'Chorus'}), el('th',{text:''}))),
      el('tbody', {}, ...rows.map(s => el('tr', {},
        el('td', {text:s.title}), el('td', {text:s.artist || '—'}),
        el('td', {text:s.artist_username ? '@' + s.artist_username : '—'}), el('td', {text:mmss(s.hook_sec) || '—'}),
        el('td', {}, el('button', {class:'btn small', text:'Credit', onclick: () => edit(s)})))))));
  };
  const edit = (song) => {
    const artist = el('input', {type:'text', maxlength:80, value:song.artist || '', placeholder:'Artist name as it should show'});
    const user = el('input', {type:'text', maxlength:40, value:song.artist_username || '', placeholder:'Their Wano username, without @ (optional)'});
    const hook = el('input', {type:'text', maxlength:6, value:mmss(song.hook_sec), placeholder:'Chorus starts at, e.g. 0:45 (optional)'});
    const links = Object.fromEntries(CREDIT_SITES.map(([k, label]) => [k, el('input', {type:'url', maxlength:300, value:(song.artist_links || {})[k] || '', placeholder:label + ' link (https://…)'})]));
    const save = el('button', {class:'btn', text:'Save credit', onclick: async () => {
      try {
        const body = {artist: artist.value, artist_username: user.value.trim().replace(/^@/, ''), hook_sec: parseMmss(hook.value),
                      artist_links: Object.fromEntries(Object.entries(links).map(([k, i]) => [k, i.value.trim()]))};
        save.disabled = true;
        const out = await api('PUT', `/admin/music/songs/${encodeURIComponent(song.id)}/credit`, body);
        Object.assign(song, out, {artist_links: out.artist_links});
        toast(`Saved credit for ${song.title}`);
        form.replaceChildren(); show();
      } catch (e) { toast(e.message, true); }
      finally { save.disabled = false; }
    }});
    form.replaceChildren(el('div', {class:'card'}, el('h3', {text:`Credit: ${song.title}`}),
      el('p', {class:'muted', text:'Shown on the song in the app: the artist, a link to their Wano profile, and where to stream it. Only songs the artist has agreed Wano can use.'}),
      artist, user, hook, ...CREDIT_SITES.map(([k]) => links[k]),
      el('div', {}, save, el('button', {class:'btn ghost', text:'Cancel', onclick: () => form.replaceChildren()}))));
    form.scrollIntoView({behavior:'smooth'});
  };
  search.addEventListener('input', show);
  show();
  box.append(el('h2', {text:'Artist credit'}), el('p', {class:'muted', text:'Give each song its artist: their Wano account and streaming links show on the song, and the app starts the song at the chorus.'}), search, form, list);
  return box;
};

// ------------------------------------------------------------ start

async function start() {
  if (!token) return showLogin();
  let me;
  try { me = await api("GET", "/admin/me"); }
  catch (e) { if (e.status !== 401) logout(e.status === 403 ? "That account isn't an admin." : e.message); return; }
  $("who").textContent = "@" + me.username;
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
  const want = (location.hash || "").slice(1);
  go(PAGES.some(([id]) => id === want) ? want : "overview");
}

start();
