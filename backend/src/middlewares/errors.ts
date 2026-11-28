import type { NextFunction, Request, Response } from "express";

export function notFound(_request: Request, response: Response) {
  response.status(404).json({ error: { code: "NOT_FOUND", message: "Route inconnue." } });
}

export function handleError(error: unknown, _request: Request, response: Response, next: NextFunction) {
  if (response.headersSent) {
    next(error);
    return;
  }
  const malformed = error instanceof SyntaxError && "status" in error && error.status === 400;
  response.status(malformed ? 400 : 500).json({
    error: { code: malformed ? "INVALID_JSON" : "INTERNAL_ERROR", message: malformed ? "JSON invalide." : "Une erreur est survenue." },
  });
}
