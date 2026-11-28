import "dotenv/config";
import { createApp } from "./app.js";
import { createDatabase } from "./config/database.js";

const databaseUrl = process.env.DATABASE_URL;
if (!databaseUrl) throw new Error("DATABASE_URL est requise.");

const port = Number(process.env.PORT ?? "3000");
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("PORT est invalide.");

const database = createDatabase(databaseUrl);
const server = createApp(() => database.$queryRaw`SELECT 1`).listen(port, "0.0.0.0", () => {
  console.log("Express écoute sur le port", port);
});

function shutdown() {
  server.close(() => {
    void database.$disconnect().catch(() => { process.exitCode = 1; });
  });
}
process.once("SIGTERM", shutdown);
process.once("SIGINT", shutdown);
