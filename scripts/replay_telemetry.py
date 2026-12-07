"""Send timestamped telemetry to the MaintenAI API using a Keycloak service account."""

import argparse
import csv
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

FLOAT_LIMITS = {"temperatureC": (-100, 1000), "vibrationMmS": (0, 1000), "currentA": (0, 10000)}
FIELDS = {"measuredAt", "rotationalSpeedRpm", *FLOAT_LIMITS}



class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


open_http = build_opener(NoRedirect()).open


def parse_measurement(row, machine):
    timestamp = datetime.fromisoformat(row["measuredAt"])
    if timestamp.tzinfo is None or timestamp > datetime.now(timezone.utc):
        raise ValueError("horodatage futur ou sans fuseau horaire")
    reading = {"machineId": str(machine), "measuredAt": timestamp.isoformat()}
    for field, (minimum, maximum) in FLOAT_LIMITS.items():
        value = float(row[field])
        if not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError(f"valeur invalide pour {field}")
        reading[field] = value
    rpm = int(row["rotationalSpeedRpm"])
    if not 0 <= rpm <= 1000000:
        raise ValueError("vitesse de rotation invalide")
    return {**reading, "rotationalSpeedRpm": rpm}


def read_csv(path, machine, skip_invalid):
    readings = []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not FIELDS.issubset(reader.fieldnames or []):
            raise ValueError("colonnes de télémétrie manquantes")
        for row in reader:
            try:
                readings.append(parse_measurement(row, machine))
            except (ValueError, TypeError) as error:
                message = f"Ligne {reader.line_num} : {error}"
                if not skip_invalid:
                    raise ValueError(message) from error
                print(message + " (ignorée)", file=sys.stderr)
    if not readings:
        raise ValueError("aucune mesure valide à envoyer")
    return readings


def check_url(url):
    parsed = urlsplit(url)
    local_http = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if (parsed.scheme != "https" and not local_http) or not parsed.hostname or parsed.username is not None:
        raise ValueError("utilise HTTPS ou une URL HTTP locale")


class ServiceToken:
    def __init__(self, endpoint, client_id, secret):
        self.endpoint = endpoint
        self.form = urlencode({"grant_type": "client_credentials", "client_id": client_id,
                               "client_secret": secret}).encode()
        self.value = ""
        self.refresh_at = 0

    def get(self):
        if time.monotonic() >= self.refresh_at:
            started = time.monotonic()
            request = Request(self.endpoint, self.form, {"Content-Type": "application/x-www-form-urlencoded"})
            with open_http(request, timeout=10) as response:
                token = json.load(response)
            self.value = token["access_token"]
            self.refresh_at = started + max(0, token["expires_in"] - 10)
        return self.value


def send(api, reading, token):
    request = Request(api + "/api/measurements", json.dumps(reading).encode(), {
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
    })
    try:
        with open_http(request, timeout=10) as response:
            return response.status
    except HTTPError as error:
        if error.code == 409:
            return 409
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--machine-id", required=True, type=UUID)
    parser.add_argument("--api-url", default="http://127.0.0.1:8080")
    parser.add_argument("--issuer", default="http://127.0.0.1:8180/realms/maintenai")
    parser.add_argument("--client-id", default="maintenai-simulator")
    parser.add_argument("--interval", type=float, default=0, help="Pause entre deux envois, en secondes.")
    parser.add_argument("--skip-invalid", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not math.isfinite(args.interval) or args.interval < 0:
        parser.error("--interval doit être positif ou nul")
    try:
        readings = read_csv(args.csv, args.machine_id, args.skip_invalid)
        if args.dry_run:
            print(f"{len(readings)} mesure(s) valide(s).")
            return 0
        check_url(args.api_url)
        check_url(args.issuer)
        secret = os.environ.get("MAINTENAI_TELEMETRY_CLIENT_SECRET")
        if not secret:
            raise ValueError("renseigne MAINTENAI_TELEMETRY_CLIENT_SECRET")
        token = ServiceToken(args.issuer.rstrip("/") + "/protocol/openid-connect/token", args.client_id, secret)
        created = duplicates = 0
        for index, reading in enumerate(readings):
            if index:
                time.sleep(args.interval)
            status = send(args.api_url.rstrip("/"), reading, token.get())
            if status == 201:
                created += 1
            elif status == 409:
                duplicates += 1
            else:
                raise ValueError(f"statut inattendu de l’API : HTTP {status}")
        print(f"{created} mesure(s) créée(s), {duplicates} doublon(s) ignoré(s).")
    except HTTPError as error:
        print(f"Envoi interrompu : HTTP {error.code}. Vérifie le client Keycloak, son rôle et l’équipement.", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Rejeu impossible : {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
