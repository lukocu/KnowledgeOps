import { useT } from "../../i18n/context";
import { Icon } from "./Icon";

/**
 * Komunikat o spadku wyszukiwania do BM25 (kanwa nie ma tego stanu): styl neutralnej
 * noty z kanwy (S2) z bursztynową ikoną ostrzeżenia. Znaczenie niosą słowa i ikona.
 * W audycie (`claims`) widoczny, gdy spadek dotknął choć jednej tezy.
 */
export function RetrievalFallbackNotice({
  className = "",
  ...source
}: { className?: string } & (
  | { fallbackReason: string | null | undefined; claims?: never }
  | { claims: { fallback: number; total: number }; fallbackReason?: never }
)) {
  const t = useT();
  const { claims } = source;
  const visible = claims ? claims.fallback > 0 : source.fallbackReason != null;
  if (!visible) return null;

  return (
    <div
      role="status"
      className={
        "flex max-w-[820px] items-start gap-2.5 rounded-lg bg-surface px-3.5 py-2.5 text-sm leading-[22px] text-text " +
        className
      }
    >
      <Icon size={16} className="mt-[3px] flex-none text-partial-icon">
        <path d="M12 4l9 16H3z" />
        <path d="M12 10v4M12 17h.01" />
      </Icon>
      <span className="min-w-0">
        {claims
          ? t("retrieval.fallbackAudit", {
              n: claims.fallback,
              total: claims.total,
            })
          : t("retrieval.fallback")}
      </span>
    </div>
  );
}
