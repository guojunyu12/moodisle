// Subjects are derived from what is actually depicted in the local catalog.
// The source library's collection and directory URLs use different identifiers.
const tagged = (...terms) => (item) =>
  (item.tags_en || []).some((tag) => terms.includes(tag.toLowerCase()));
const subject = (pattern) => (item) =>
  pattern.test([item.title_en, ...(item.tags_en || [])].join(" "));
const hasKind = (kind) => (item) => item.kind === kind;
const hasId = (...ids) => (item) => ids.includes(item.id);
const originalCharacter = (item) =>
  item.license === "Moodisle Original" && ["emoji", "gif", "meme"].includes(item.kind);
const captionCard = (item) =>
  item.kind === "meme" && (originalCharacter(item) || item.credit?.includes("original Moodisle caption"));
const cartoon = tagged("cartoon", "cartoon character");
const blob = (item) => item.id.startsWith("blob-");
const animalWords = /\b(animals?|kittens?|pupp(?:y|ies)|cats?|dogs?|rabbits?|fox(?:es)?|frogs?|ducks?|owls?|peacocks?|butterfl(?:y|ies)|pandas?|squirrels?|otters?)\b/i;
const animalSubject = subject(animalWords);
export const animal = (item) => item.kind === "artwork"
  ? (item.tags_en || []).some((tag) => animalWords.test(tag))
  : originalCharacter(item) || (!food(item) && animalSubject(item));
const places = (item) => item.kind === "artwork" &&
  subject(/landscape|fuji|bridge|paris street|pontoise|shiba|roxbury|prout's neck/i)(item);
const technology = subject(/\b(keyboard|typing|programming|programmer|coding|robot|computer)\b/i);
const performing = subject(/\b(guitar|microphone|drum|saxophone|music|game|gamer|dancing|dancer|dance)\b/i);
const props = hasId("blob-camera", "blob-keyboard", "blob-guitar", "blob-drum",
  "blob-saxophone", "blob-microphone", "blob-gift", "fluent-1f388", "fluent-1f38a", "fluent-1f389");
const emojiCode = (item) => item.id.startsWith("fluent-") ? Number.parseInt(item.id.slice(7), 16) : NaN;
const codeIn = (code, start, end) => start <= code && code <= end;
const actualFood = hasId("coffee-otter", "snack-otter", "dinner-panda", "blob-nomcookie", "blob-popcorn", "blob-cocoa", "blob-sip");
function food(item) {
  const cp = emojiCode(item);
  return actualFood(item) || codeIn(cp, 0x1f345, 0x1f37f) || codeIn(cp, 0x1f950, 0x1f96f) ||
    codeIn(cp, 0x1f9c0, 0x1f9cb) || cp === 0x1f382 || cp === 0x2615;
}
function gestures(item) {
  const cp = emojiCode(item);
  return codeIn(cp, 0x1f446, 0x1f450) || codeIn(cp, 0x1faf0, 0x1faf8) ||
    codeIn(cp, 0x1f918, 0x1f91f) || codeIn(cp, 0x270a, 0x270d) ||
    [0x261d, 0x1f440, 0x1f4aa, 0x1f590, 0x1f596, 0x1f64c, 0x1f64f, 0x1f90c, 0x1f90f, 0x1f932].includes(cp);
}
function signs(item) {
  const cp = emojiCode(item);
  return codeIn(cp, 0x1f493, 0x1f49f) || codeIn(cp, 0x1fa75, 0x1fa77) ||
    [0x2728, 0x2764, 0x1f48c, 0x1f4a4, 0x1f4a6, 0x1f4a8, 0x1f4ab, 0x1f4af, 0x1f5a4, 0x1f90d, 0x1f90e, 0x1f9e1].includes(cp);
}
const nature = tagged("flowers", "landscape", "waves", "winter", "moon");
const emotional = subject(/\b(face|grin|giggle|smile|cry|love|weep|sigh|angry|happy|sad|panic)\b/i);
const unicodeGroup = (name, otherMedia) => (item) =>
  item.unicode_group
    ? item.unicode_group === name || item.unicode_groups?.includes(name)
    : otherMedia(item);

export const referenceCollections = [
  ["activities", "活动", "Activities", unicodeGroup("Activities", performing)],
  ["animals-nature", "动物与自然", "Animals & nature", unicodeGroup("Animals & Nature", (item) => animal(item) || nature(item))],
  ["classic-art", "古典名画", "Classic art", (item) => item.kind === "artwork" && item.id.startsWith("artic-")],
  ["cn-memes", "中文表情包", "Chinese memes", captionCard],
  ["food-drink", "食物饮料", "Food & drink", unicodeGroup("Food & Drink", food)],
  ["meme-templates", "梗图模板", "Meme templates", (item) => originalCharacter(item) || captionCard(item)],
  ["objects", "物品", "Objects", unicodeGroup("Objects", props)],
  ["people-body", "人物与手势", "People & body", unicodeGroup("People & Body", gestures)],
  ["programmer-memes", "程序员梗", "Programmer memes", (item) => !item.unicode_group && technology(item)],
  ["reaction-photos", "反应照片", "Reaction photos", hasKind("photo")],
  ["smileys-emotion", "表情与情绪", "Smileys & emotion", unicodeGroup("Smileys & Emotion", (item) => (blob(item) || item.id.startsWith("fluent-")) && emotional(item) && !food(item))],
  ["symbols", "符号", "Symbols", unicodeGroup("Symbols", signs)],
  ["travel-places", "旅行地点", "Travel & places", unicodeGroup("Travel & Places", places)],
];

for (const collection of referenceCollections) {
  const [slug, , , matches] = collection;
  collection[3] = (item) =>
    item.reference_collection === slug || Boolean(item.reference_positions?.[slug]) || matches(item);
}

export const directoryThemes = [
  ["deepseek-whale-girl", "鲸鱼娘", "DeepSeek Whale Girl", (item) => item.source_collection === "蓝色大肥鱼 · MX1951", "character"],
  ["blobfox", "软糖狐", "Blobfox", (item) => item.source_collection === "Blobfox", "character"],
  ["bunhd", "软团兔", "BunHD", (item) => item.source_collection === "BunHD", "character"],
  ["classic", "经典 Blob 表情", "Classic Blob reactions", blob],
  ["cartoon", "卡通角色", "Cartoon characters", (item) => originalCharacter(item) || blob(item) || cartoon(item)],
  ["anime", "动漫与漫画", "Anime & comics", tagged("anime", "manga", "webcomic")],
  ["games", "游戏", "Gaming", tagged("game", "gaming", "gamer", "video game")],
  ["film", "影视综艺", "Film & television", tagged("film still", "television", "tv show", "cinema")],
  ["reactions", "情绪反应", "Emotional reactions", (item) => item.category === "mood" && item.kind !== "artwork"],
  ["text", "文字表情", "Captioned reactions", captionCard],
  ["reaction-memes", "聊天反应图", "Reaction memes", (item) => ["gif", "meme"].includes(item.kind)],
  ["internet-culture", "网络表情文化", "Internet emoji culture", blob],
  ["dev-ai", "编程与 AI", "Coding & AI", technology],
];

// #hot and #trending are rendered from topic counts and observed site usage.
export const directoryAnchors = [
  "trending", "classic", "animals", "cartoon", "anime", "games", "film",
  "work", "school", "love", "reactions", "greetings", "holidays", "text",
  "tech", "life", "meme-templates", "reaction-memes", "internet-culture", "dev-ai",
];
