import { defineConfig } from "cf";

export default defineConfig({
  name: "keeper-desk-sync",
  main: "./src/index.ts",
  compatibility_date: "2026-03-01",
  observability: {
    enabled: true,
    traces: {
      enabled: true,
    },
  },
  r2_buckets: [
    {
      binding: "SYNC_BUCKET",
      bucket_name: "keeper-desk-sync",
    },
  ],
  durable_objects: {
    bindings: [
      {
        name: "RELAY_HUB",
        class_name: "RelayHub",
      },
    ],
  },
  migrations: [
    {
      tag: "v1",
      new_sqlite_classes: ["RelayHub"],
    },
  ],
  assets: {
    directory: "../frontend/dist",
    binding: "ASSETS",
    not_found_handling: "single-page-application",
    run_worker_first: ["/v1/*", "/relay/*"],
  },
});
