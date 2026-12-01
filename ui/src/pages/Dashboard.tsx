import { useQuery } from "@tanstack/react-query";

import { api } from "../api";
import type { Health } from "../types";

const EVERY_2_SECONDS = 2000;

function Light({ label, up }: { label: string; up: boolean }) {
  return <span className={`light ${up ? "up" : "down"}`}>{label}: {up ? "up" : "down"}</span>;
}

/** Whether the crawler can work right now, refreshed every 2 seconds. */
export function HealthStrip() {
  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => api.get<Health>("/health"),
    refetchInterval: EVERY_2_SECONDS,
  });
  if (!health.data) {
    return <p className="muted">{health.isError ? "The API does not answer." : "Checking…"}</p>;
  }
  const { database, redis, rabbitmq, queue_length, active_workers } = health.data;
  return (
    <section className="health">
      <Light label="Database" up={database} />
      <Light label="Redis" up={redis} />
      <Light label="RabbitMQ" up={rabbitmq} />
      <span>Queue: {queue_length ?? "?"} waiting</span>
      <span>Workers: {active_workers}</span>
    </section>
  );
}

export function Dashboard() {
  return (
    <>
      <h1>Dashboard</h1>
      <HealthStrip />
    </>
  );
}
