import { siteUrl } from "./site-url.js";
let showcaseRequest;

export async function readShowcase(lang) {
  showcaseRequest ??= fetch(siteUrl('/assets/demo-reference/showcase.json')).then(response =>
    response.ok ? response.json() : null
  ).catch(() => null);
  const showcase = await showcaseRequest;
  return showcase?.[lang === 'en' ? 'en' : 'zh'] || null;
}

export function showExamplePairs(element, cases, { t, escape, apply, destination, initial = 0 }) {
  function show(index) {
    const current = cases[index];
    const tile = (media, label) => `<figure><div><img style="object-fit:contain;transform:none" src="${escape(siteUrl(media.src))}" alt="${escape(current.name + ' · ' + label)}"></div><figcaption>${label}</figcaption></figure>`;
    const action = escape(t('用这个做同款', 'Remix this example'));
    const submit = destination
      ? `<a class="wb-secondary" data-nav data-apply-tour href="${escape(siteUrl(destination(current)))}">${action}</a>`
      : `<button type="button" class="wb-secondary" data-apply-tour>${action}</button>`;
    element.innerHTML = `<div class="studio-example-top">${tile(current.reference, t('参考图', 'Reference'))}<span aria-hidden="true">→</span>${tile(current.result, t('生成结果', 'Generated result'))}<p class="studio-tour-prompt"><span>${escape(current.action)}</span><strong>${escape(current.caption)}</strong></p></div><div class="studio-example-bottom"><div class="studio-example-picker">${cases.map((entry, n) => `<button type="button" aria-label="${escape(entry.name)}" aria-pressed="${index === n}" data-tour="${n}"><img src="${escape(siteUrl(entry.reference.src))}" alt=""></button>`).join('')}</div>${submit}</div>`;
    for (const button of element.querySelectorAll('[data-tour]')) {
      button.onclick = () => show(Number(button.dataset.tour));
    }
    if (apply) element.querySelector('[data-apply-tour]').onclick = () => apply(current);
  }
  show(initial);
}
