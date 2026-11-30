CREATE TYPE "MachineStatus" AS ENUM ('ACTIVE', 'UNAVAILABLE', 'MAINTENANCE', 'DISABLED');

CREATE TABLE "industrial_site" (
    "id" UUID NOT NULL,
    "name" TEXT NOT NULL,
    "location" TEXT NOT NULL,
    "description" TEXT,
    CONSTRAINT "industrial_site_pkey" PRIMARY KEY ("id")
);

CREATE TABLE "machine" (
    "id" UUID NOT NULL,
    "site_id" UUID NOT NULL,
    "serial_number" TEXT NOT NULL,
    "name" TEXT NOT NULL,
    "type" TEXT NOT NULL,
    "status" "MachineStatus" NOT NULL DEFAULT 'ACTIVE',
    "description" TEXT,
    "configuration" JSONB NOT NULL DEFAULT '{}',
    "commissioned_at" TIMESTAMPTZ(3),
    "created_at" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT "machine_pkey" PRIMARY KEY ("id")
);

CREATE UNIQUE INDEX "machine_serial_number_key" ON "machine"("serial_number");
CREATE INDEX "machine_site_id_idx" ON "machine"("site_id");

ALTER TABLE "machine" ADD CONSTRAINT "machine_site_id_fkey"
FOREIGN KEY ("site_id") REFERENCES "industrial_site"("id") ON DELETE RESTRICT ON UPDATE CASCADE;
