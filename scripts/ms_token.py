"""
Microsoft IMAP XOAUTH2 access-token helper (Device Code flow).

Usage (Windows Command Prompt):
  pip install msal
  python scripts/ms_token.py --client-id YOUR_CLIENT_ID

For personal @outlook.com accounts, this uses the "consumers" authority.
"""

from __future__ import annotations

import argparse
import sys


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--client-id",
        required=True,
        help="Application (client) ID from App registrations",
    )
    parser.add_argument(
        "--tenant",
        default="consumers",
        help='Authority tenant: "consumers" for personal Outlook.com, or your tenant ID for work/school',
    )
    parser.add_argument(
        "--scope",
        default="https://outlook.office.com/IMAP.AccessAsUser.All",
        help="IMAP delegated scope to request",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print extra diagnostics on failures (recommended when troubleshooting).",
    )
    args = parser.parse_args()

    try:
        import msal  # type: ignore
    except Exception:
        print("Missing dependency: msal. Install with: pip install msal", file=sys.stderr)
        return 2

    def start_flow(tenant: str, scope: str):
        authority = f"https://login.microsoftonline.com/{tenant}"
        app = msal.PublicClientApplication(args.client_id, authority=authority)
        return app, app.initiate_device_flow(scopes=[scope])

    app, flow = start_flow(args.tenant, args.scope)
    if not flow or "message" not in flow:
        err = None
        if isinstance(flow, dict):
            err = (flow.get("error_description") or flow.get("error") or "").strip() or None
        if args.verbose and isinstance(flow, dict):
            print("Device-code flow response (raw):", flow, file=sys.stderr)
        if err:
            print(f"Failed to start device-code flow: {err}", file=sys.stderr)
        else:
            print(
                "Failed to start device-code flow.\n\n"
                "Common fixes:\n"
                "- Ensure your app registration allows personal Microsoft accounts (for @outlook.com).\n"
                "- In App registrations → Authentication: enable 'Allow public client flows'.\n"
                "- If your network blocks Microsoft login endpoints, try a different network.\n\n"
                "Try again with verbose output:\n"
                f"  python scripts/ms_token.py --client-id {args.client_id} --verbose\n",
                file=sys.stderr,
            )
        return 3

    print(flow["message"])
    # Also print explicit fields so the user can try alternate URLs if needed.
    v_uri = flow.get("verification_uri") or flow.get("verification_url") or ""
    u_code = flow.get("user_code") or ""
    expires_in = flow.get("expires_in")
    interval = flow.get("interval")
    if v_uri and u_code:
        print("\nVERIFY_URL:")
        print(v_uri)
        print("\nCODE:")
        print(u_code)
        if expires_in:
            print(f"\nEXPIRES_IN_SECONDS: {expires_in}")
        if interval:
            print(f"RETRY_INTERVAL_SECONDS: {interval}")
        # Convenience alternate URLs (some networks block one but not the other).
        print("\nALTERNATE_URLS:")
        print(f"https://www.microsoft.com/link?otc={u_code}")
        print("https://microsoft.com/devicelogin")
        print("https://aka.ms/devicelogin")
    result = app.acquire_token_by_device_flow(flow)
    if not isinstance(result, dict) or "access_token" not in result:
        if args.verbose:
            print("Token result (raw):", result, file=sys.stderr)
        msg = None
        if isinstance(result, dict):
            msg = (result.get("error_description") or result.get("error") or "").strip() or None
        print("Failed to acquire token." + (f" {msg}" if msg else ""), file=sys.stderr)
        return 4

    print("\nACCESS_TOKEN:\n")
    print(result["access_token"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
