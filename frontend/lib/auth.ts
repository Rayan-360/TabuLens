// Signing in through Supabase. Without the two settings (.env.local.example) there is no
// sign-in, and the website works as it does for one person on one computer.

import { AuthClient } from "@supabase/auth-js";

const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const key = process.env.NEXT_PUBLIC_SUPABASE_KEY;

// PKCE returns from Google with ?code=, which leaves the part after # to our own addresses.
export const auth = url && key
  ? new AuthClient({ url: `${url}/auth/v1`, headers: { apikey: key }, storageKey: "tabulens-sign-in", flowType: "pkce" })
  : null;

/** The header that tells the backend who is asking. */
export async function signedInHeader(): Promise<Record<string, string>> {
  const session = auth && (await auth.getSession()).data.session;       // renewed first if it is about to end
  return session ? { Authorization: `Bearer ${session.access_token}` } : {};
}
