import type { Request, Response } from "express";
import { databaseIsReady, type CheckDatabase } from "./health.service.js";

export function getHealth(_request: Request, response: Response) {
  response.json({ status: "ok", service: "backend" });
}

export function readiness(checkDatabase: CheckDatabase) {
  return async (_request: Request, response: Response) => {
    const ready = await databaseIsReady(checkDatabase);
    response.status(ready ? 200 : 503).json({ status: ready ? "ready" : "unavailable", service: "backend" });
  };
}
