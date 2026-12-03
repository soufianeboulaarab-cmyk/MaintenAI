import { useState } from "react";
import { register, signIn } from "../services/auth";

export function LoginPage() {
  const [error, setError] = useState("");

  return (
    <section>
      <h1>Connexion</h1>
      <div className="panel account-form">
        <button onClick={() => {
          void signIn().catch(() => setError("La connexion à Keycloak est indisponible."));
        }}>Se connecter avec Keycloak</button>
        <button onClick={() => {
          void register().catch(() => setError("L’inscription via Keycloak est indisponible."));
        }}>Créer un compte</button>
        {error && <p role="alert">{error}</p>}
      </div>
    </section>
  );
}
