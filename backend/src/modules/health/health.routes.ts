import { Router } from "express";
import { getHealth, readiness } from "./health.controller.js";
import type { CheckDatabase } from "./health.service.js";

export function healthRoutes(checkDatabase: CheckDatabase) {
  const router = Router();
  router.get("/health", getHealth);
  router.get("/ready", readiness(checkDatabase));
  return router;
}
