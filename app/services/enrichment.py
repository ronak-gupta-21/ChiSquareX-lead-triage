from typing import Tuple
import ipaddress
import socket
from urllib.parse import urlparse
import dns.resolver
import httpx
from bs4 import BeautifulSoup
from app.schemas import ExtractedLead, EnrichmentResult

FREE_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "outlook.com",
    "hotmail.com", "live.com", "icloud.com", "me.com", "aol.com",
    "protonmail.com", "proton.me", "zoho.com", "yandex.com", "gmx.com",
}


def _is_safe_public_domain(domain: str) -> Tuple[bool, str]:
    """
    SSRF Guard: Ensures domain resolves only to public, routable IP addresses.
    Blocks localhost, loopback, link-local, and RFC1918 private networks.
    """
    cleaned = domain.strip().lower().rstrip(".")
    if not cleaned or cleaned in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        return False, "Blocked unsafe/local hostname."

    try:
        addr_infos = socket.getaddrinfo(cleaned, None)
        for info in addr_infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
            ):
                return False, f"SSRF protection blocked non-public IP: {ip_str}"
        return True, ""
    except socket.gaierror:
        return False, f"DNS resolution failed for domain: {cleaned}"
    except Exception as exc:
        return False, f"Hostname validation error: {str(exc)}"


def _check_mx_records(domain: str) -> Tuple[bool, str]:
    """Performs live DNS MX record lookup."""
    try:
        resolver = dns.resolver.Resolver()
        resolver.lifetime = 4.0
        answers = resolver.resolve(domain, "MX")
        if len(answers) > 0:
            return True, ""
        return False, f"No MX records found for {domain}"
    except dns.resolver.NXDOMAIN:
        return False, f"Domain does not exist (NXDOMAIN): {domain}"
    except dns.resolver.NoAnswer:
        return False, f"No MX answer for domain: {domain}"
    except dns.resolver.Timeout:
        return False, f"DNS MX lookup timed out for {domain}"
    except Exception as exc:
        return False, f"DNS error for {domain}: {type(exc).__name__}"


from typing import Tuple


async def enrich_lead(extracted: ExtractedLead) -> EnrichmentResult:
    """
    Enriches lead with live DNS/MX check, free-email detection, and live HTTP website check.
    Degrades gracefully without raising exceptions.
    """
    errors = []
    domain_valid = False
    is_free_email = False
    website_live = False
    website_status_code = None
    website_title = None

    email_domain = None
    if extracted.email and "@" in extracted.email:
        email_domain = extracted.email.split("@")[-1].strip().lower()
        if email_domain in FREE_EMAIL_DOMAINS:
            is_free_email = True

    # Determine target domain for MX and website verification
    target_domain = None
    if extracted.company_domain:
        parsed = urlparse(
            extracted.company_domain
            if "://" in extracted.company_domain
            else f"https://{extracted.company_domain}"
        )
        target_domain = (parsed.hostname or extracted.company_domain).strip().lower()
    elif email_domain and not is_free_email:
        target_domain = email_domain

    # 1. Email & Domain MX Check
    mx_domain = email_domain or target_domain
    if mx_domain:
        if is_free_email:
            domain_valid = True  # Gmail/Outlook MX exists, flagged separately via is_free_email
        else:
            mx_ok, mx_err = _check_mx_records(mx_domain)
            domain_valid = mx_ok
            if mx_err:
                errors.append(mx_err)

    # 2. Live Company Website Check (strict 5s timeout + SSRF protection)
    if target_domain and target_domain not in FREE_EMAIL_DOMAINS:
        is_safe, safety_err = _is_safe_public_domain(target_domain)
        if not is_safe:
            errors.append(safety_err)
        else:
            url = f"https://{target_domain}"
            try:
                async with httpx.AsyncClient(
                    timeout=5.0,
                    follow_redirects=True,
                    headers={"User-Agent": "ChiSquareX-LeadEnricher/1.0"},
                ) as http_client:
                    resp = await http_client.get(url)
                    website_status_code = resp.status_code
                    if 200 <= resp.status_code < 400:
                        website_live = True
                    else:
                        errors.append(f"Website returned HTTP {resp.status_code}")

                    # Extract HTML <title>
                    if "text/html" in resp.headers.get("content-type", "").lower():
                        soup = BeautifulSoup(resp.text[:50000], "html.parser")
                        if soup.title and soup.title.string:
                            website_title = " ".join(soup.title.string.split())[:200]
            except httpx.TimeoutException:
                errors.append(f"Website check timed out after 5s for {url}")
            except httpx.RequestError as exc:
                errors.append(f"Website connection failed for {url}: {type(exc).__name__}")
            except Exception as exc:
                errors.append(f"Unexpected HTTP enrichment error: {str(exc)[:100]}")

    return EnrichmentResult(
        domain_valid=domain_valid,
        is_free_email=is_free_email,
        website_live=website_live,
        website_status_code=website_status_code,
        website_title=website_title,
        enrichment_errors=errors,
    )