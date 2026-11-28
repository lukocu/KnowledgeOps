import { ErrorScreen } from "../components/shell/ErrorScreen";
import { useT } from "../i18n/context";

/**
 * Trasa dla nieznanych adresów. Bez niej ErrorBoundary rysuje 404 już przy hydracji,
 * a index.html w trybie SPA ma pustą treść (błąd React #418).
 */
export default function NotFound() {
  const t = useT();
  return (
    <ErrorScreen
      title={t("error.notFoundTitle")}
      details={t("error.notFound")}
    />
  );
}
