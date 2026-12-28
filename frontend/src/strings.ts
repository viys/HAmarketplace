/** Bundle all panel languages so switching HA users requires no network access. */
import cs from "./locales/cs.json" with { type: "json" };
import de from "./locales/de.json" with { type: "json" };
import en from "./locales/en.json" with { type: "json" };
import es from "./locales/es.json" with { type: "json" };
import fr from "./locales/fr.json" with { type: "json" };
import id from "./locales/id.json" with { type: "json" };
import it from "./locales/it.json" with { type: "json" };
import ja from "./locales/ja.json" with { type: "json" };
import ko from "./locales/ko.json" with { type: "json" };
import nl from "./locales/nl.json" with { type: "json" };
import pl from "./locales/pl.json" with { type: "json" };
import ptBR from "./locales/pt-BR.json" with { type: "json" };
import ru from "./locales/ru.json" with { type: "json" };
import th from "./locales/th.json" with { type: "json" };
import tr from "./locales/tr.json" with { type: "json" };
import vi from "./locales/vi.json" with { type: "json" };
import zhHans from "./locales/zh-Hans.json" with { type: "json" };
import zhHant from "./locales/zh-Hant.json" with { type: "json" };

type CountKey = "supportedSummary" | "updatesSummary" | "extensionCount" | "newCount";
export type Label = Exclude<keyof typeof en, CountKey>;
type Messages = Record<Label, string> & Record<CountKey, { one: string; few?: string; other: string }>;

const translations = new Map<string, Messages>([
  ["cs", cs],
  ["de", de],
  ["en", en],
  ["es", es],
  ["fr", fr],
  ["id", id],
  ["it", it],
  ["ja", ja],
  ["ko", ko],
  ["nl", nl],
  ["pl", pl],
  ["pt-br", ptBR],
  ["ru", ru],
  ["th", th],
  ["tr", tr],
  ["vi", vi],
  ["zh-hans", zhHans],
  ["zh-hant", zhHant],
]);

// Reuse one rule set per language even when a device list contains hundreds of rows.
const plurals = new Map([...translations].map(([locale, labels]) => [labels, new Intl.PluralRules(locale)]));

/** Choose a supported HA locale, falling back to the shipped English labels. */
export function labelsFor(language?: string): Messages {
  const locale = language?.toLowerCase().replaceAll("_", "-") ?? "";
  const [base, region] = locale.split("-");
  // Explicit Chinese scripts take precedence over regions. Bare zh follows HA's Traditional alias.
  if (base === "zh") return ["hans", "cn", "sg", "my"].includes(region) ? zhHans : zhHant;
  return translations.get(locale) ?? translations.get(base) ?? en;
}

/** Format a complete localized count, including Slavic one/few/many forms. */
export function countLabel(labels: Messages, key: CountKey, count: number): string {
  const forms = labels[key];
  const category = plurals.get(labels)?.select(count);
  // Integer counts outside one and few use the general plural form.
  const template = category === "one" ? forms.one : category === "few" ? forms.few ?? forms.other : forms.other;
  return formatLabel(template, { count });
}

/** Fill a whole-sentence label without changing placeholder names. */
export function formatLabel(label: string, values: Record<string, string | number> = {}): string {
  return label.replace(/\{([a-z]+)\}/g, (_, key: string) => String(values[key] ?? ""));
}
