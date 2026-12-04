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
});
