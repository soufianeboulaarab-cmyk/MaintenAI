import express from "express";
import { healthRoutes } from "./modules/health/health.routes.js";
import type { CheckDatabase } from "./modules/health/health.service.js";
import { handleError, notFound } from "./middlewares/errors.js";

export function createApp(checkDatabase: CheckDatabase) {
  const app = express();
  app.disable("x-powered-by");
  app.use(express.json({ limit: "100kb" }));
  const health = healthRoutes(checkDatabase);
  app.use("/", health);
  app.use("/api", health);
  app.use(notFound);
  app.use(handleError);
  return app;
}
