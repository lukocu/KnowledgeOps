import { DemoBadge } from "./DemoBadge";

type Props = {
  title: string;
  details: string;
  stack?: string;
};

export function ErrorScreen({ title, details, stack }: Props) {
  return (
    <main className="pt-16 p-4 container mx-auto">
      {/* Ekran błędu jest poza układem z nagłówkiem, a DEMO ma być na każdym ekranie. */}
      <div className="mb-4">
        <DemoBadge />
      </div>
      <h1>{title}</h1>
      <p>{details}</p>
      {stack && (
        <pre className="w-full p-4 overflow-x-auto">
          <code>{stack}</code>
        </pre>
      )}
    </main>
  );
}
