import { readFile } from "node:fs/promises";
import path from "node:path";
import ChatWindow from "@/components/ChatWindow";
import type { CatalogTable, MetricDefinition } from "@/lib/types";

export default async function HomePage() {
  const dataRoot = path.resolve(process.cwd(), "../data");
  const [tables, metrics] = await Promise.all([
    readFile(path.join(dataRoot, "schema_description.json"), "utf8"),
    readFile(path.join(dataRoot, "metrics.json"), "utf8"),
  ]);
  return <ChatWindow tables={JSON.parse(tables) as CatalogTable[]} metrics={JSON.parse(metrics) as MetricDefinition[]} />;
}
