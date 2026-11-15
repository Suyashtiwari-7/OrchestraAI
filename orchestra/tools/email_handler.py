"""Outlook COM, SMTP, and IMAP email automation handler."""

import logging
from typing import Dict, Any, List, Optional

logger = logging.getLogger("orchestra.email")


def _get_outlook():
    try:
        import win32com.client
        return win32com.client.Dispatch("Outlook.Application")
    except Exception as e:
        logger.error(f"Could not connect to Outlook: {e}")
        raise RuntimeError("Microsoft Outlook is not installed or not running. Please open Outlook first.") from e


def _mailto_fallback(to: str, subject: str, body: str, cc: str = "", bcc: str = "") -> Dict[str, Any]:
    import urllib.parse
    import webbrowser
    query = {k: v for k, v in (("subject", subject), ("body", body), ("cc", cc), ("bcc", bcc)) if v}
    mailto_url = f"mailto:{to}" + (f"?{urllib.parse.urlencode(query, quote_via=urllib.parse.quote)}" if query else "")
    try:
        webbrowser.open(mailto_url)
        return {
            "success": True, "action": "mailto_fallback", "to": to, "subject": subject,
            "details": "Outlook COM unavailable and SMTP unconfigured. Opened draft in default email client; configure SMTP_* in .env for background sending.",
        }
    except Exception as err:
        return {"success": False, "error": f"Outlook COM not registered, and mailto fallback failed: {err}"}


def _compose_outlook_mail(to: str, subject: str, body: str, cc: str = "", bcc: str = "", send: bool = False) -> None:
    mail = _get_outlook().CreateItem(0)
    mail.To, mail.Subject, mail.Body = to, subject, body
    if cc:
        mail.CC = cc
    if bcc:
        mail.BCC = bcc
    mail.Send() if send else mail.Save()


def draft_email(to: str, subject: str, body: str, cc: str = "", bcc: str = "") -> Dict[str, Any]:
    try:
        _compose_outlook_mail(to, subject, body, cc, bcc, send=False)
        return {"success": True, "action": "draft_email", "to": to, "subject": subject, "body": body, "cc": cc, "bcc": bcc, "details": f"Email draft created in Outlook.\nTo: {to}\nSubject: {subject}"}
    except Exception as e:
        logger.warning(f"Outlook COM failed, falling back to mailto: {e}")
        return _mailto_fallback(to, subject, body, cc, bcc)


def _send_email_smtp(
    to: str, subject: str, body: str, cc: str = "", bcc: str = "",
    smtp_server_override: Optional[str] = None, smtp_port_override: Optional[int] = None,
    smtp_email_override: Optional[str] = None, smtp_password_override: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from ..config import settings

    server_host = smtp_server_override or settings.smtp_server
    port = int(smtp_port_override or settings.smtp_port or 587)
    sender = smtp_email_override or settings.smtp_email
    password = smtp_password_override or settings.smtp_password
    if not all([server_host, sender, password]):
        return None

    server = None
    try:
        msg = MIMEMultipart()
        msg["From"], msg["To"], msg["Subject"] = sender, to, subject
        if cc:
            msg["Cc"] = cc
        msg.attach(MIMEText(body, "plain"))

        server = smtplib.SMTP_SSL(server_host, port, timeout=15) if port == 465 else smtplib.SMTP(server_host, port, timeout=15)
        if port != 465:
            server.starttls()
        server.login(sender, password)
        recipients = [addr.strip() for f in (to, cc, bcc) if f for addr in f.split(";") if addr.strip()]
        server.sendmail(sender, recipients, msg.as_string())
        return {"success": True, "action": "send_email_smtp", "to": to, "subject": subject, "details": f"Email sent successfully to {to} via SMTP in the background."}
    except Exception as e:
        logger.error(f"SMTP sending failed: {e}")
        return {"success": False, "error": f"SMTP connection failed: {e}"}
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass


def send_email(
    to: str, subject: str, body: str, cc: str = "", bcc: str = "",
    smtp_server: Optional[str] = None, smtp_port: Optional[int] = None,
    smtp_email: Optional[str] = None, smtp_password: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        _compose_outlook_mail(to, subject, body, cc, bcc, send=True)
        return {"success": True, "action": "send_email", "to": to, "subject": subject, "details": f"Email sent successfully to {to}."}
    except Exception as e:
        logger.warning(f"Outlook COM failed, trying SMTP: {e}")
        smtp_res = _send_email_smtp(to, subject, body, cc, bcc, smtp_server, smtp_port, smtp_email, smtp_password)
        if smtp_res is not None and smtp_res["success"]:
            return smtp_res
        if smtp_res is not None:
            logger.warning(f"SMTP sending failed ({smtp_res.get('error')}). Falling back to mailto.")
        return _mailto_fallback(to, subject, body, cc, bcc)


def _decode_mime_header(raw_val: Any, default: str) -> str:
    if not raw_val:
        return default
    from email.header import decode_header
    try:
        return "".join(p.decode(enc or "utf-8", errors="replace") if isinstance(p, bytes) else p for p, enc in decode_header(raw_val)) or default
    except Exception:
        return str(raw_val)


def _extract_imap_body(msg) -> str:
    parts = [p for p in msg.walk() if p.get_content_type() == "text/plain" and "attachment" not in str(p.get("Content-Disposition"))] if msg.is_multipart() else [msg]
    for part in parts:
        try:
            payload = part.get_payload(decode=True)
            if payload is not None:
                return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
    return ""


def _parse_email_timestamp(val: Any) -> float:
    if not val:
        return 0.0
    from datetime import datetime, timezone
    from email.utils import parsedate_to_datetime
    if hasattr(val, "timestamp"):
        try:
            return val.timestamp()
        except Exception:
            pass
    text = str(val).strip()
    try:
        dt = parsedate_to_datetime(text)
        return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).timestamp()
    except Exception:
        pass
    try:
        return datetime.fromisoformat(text).timestamp()
    except Exception:
        return 0.0


def _finalize_email_list(emails: List[Dict[str, Any]], count: int) -> List[Dict[str, Any]]:
    try:
        emails.sort(key=lambda x: (_parse_email_timestamp(x.get("received_raw")), str(x.get("received_raw", ""))), reverse=True)
    except Exception:
        pass
    final = emails[:count]
    for idx, em in enumerate(final, 1):
        em["index"] = idx
    return final


def _read_inbox_imap(count: int = 5) -> List[Dict[str, Any]]:
    import email
    import imaplib
    from ..config import settings

    accounts = settings.get_imap_accounts()
    if not accounts:
        return []

    all_emails, errors = [], []
    for acc in accounts:
        mail = None
        try:
            mail = imaplib.IMAP4_SSL(acc["server"], acc["port"], timeout=15)
            mail.login(acc["email"], acc["password"])
            mail.select("inbox")
            status, messages = mail.search(None, "ALL")
            if status != "OK" or not messages[0]:
                continue
            for mail_id in messages[0].split()[::-1][:count]:
                st, data = mail.fetch(mail_id, "(RFC822)")
                if st != "OK":
                    continue
                for part in data:
                    if isinstance(part, tuple):
                        msg = email.message_from_bytes(part[1])
                        sender = _decode_mime_header(msg["From"], "Unknown")
                        body = _extract_imap_body(msg)
                        date_str = msg["Date"] or ""
                        all_emails.append({
                            "subject": _decode_mime_header(msg["Subject"], "(No Subject)"),
                            "sender": sender, "sender_email": sender,
                            "received": date_str, "received_raw": date_str,
                            "preview": body[:200].strip() if body else "(No content preview available)",
                            "unread": False, "account": acc["email"],
                        })
        except Exception as e:
            logger.error(f"IMAP read failed for {acc['email']}: {e}")
            errors.append(f"{acc['email']}: {e}")
        finally:
            if mail is not None:
                for fn in (mail.close, mail.logout):
                    try:
                        fn()
                    except Exception:
                        pass

    if not all_emails and errors:
        raise RuntimeError(f"IMAP connection failed for all accounts: {'; '.join(errors)}")
    return _finalize_email_list(all_emails, count)


def read_inbox(count: int = 5, folder: str = "Inbox") -> List[Dict[str, Any]]:
    try:
        namespace = _get_outlook().GetNamespace("MAPI")
    except Exception as e:
        from ..config import settings
        if settings.get_imap_accounts():
            return _read_inbox_imap(count)
        raise RuntimeError(
            "Could not connect to Outlook COM. Verify Outlook is open, or configure IMAP credentials in .env. "
            f"Original error: {e}"
        ) from e

    all_emails, default_inbox = [], None
    try:
        default_inbox = namespace.GetDefaultFolder(6)
        if default_inbox:
            _extract_from_folder(default_inbox, all_emails, count)
    except Exception:
        pass

    try:
        for store in namespace.Stores:
            try:
                for f in store.GetRootFolder().Folders:
                    if f.Name.lower() in ("inbox", "received", "boîte de réception", "posteingang"):
                        if not (default_inbox and f.EntryID == default_inbox.EntryID):
                            _extract_from_folder(f, all_emails, count)
            except Exception:
                continue
    except Exception:
        pass
    return _finalize_email_list(all_emails, count)


def _extract_from_folder(folder, emails_list, max_count):
    try:
        messages = folder.Items
        messages.Sort("[ReceivedTime]", True)
        added = 0
        for msg in messages:
            if added >= max_count:
                break
            try:
                emails_list.append({
                    "subject": msg.Subject or "(No Subject)",
                    "sender": msg.SenderName or "Unknown",
                    "sender_email": msg.SenderEmailAddress or "",
                    "received": str(msg.ReceivedTime),
                    "received_raw": msg.ReceivedTime,
                    "preview": (msg.Body or "")[:200].strip(),
                    "unread": msg.UnRead,
                })
                added += 1
            except Exception:
                continue
    except Exception:
        pass


def reply_to_email(index: int, reply_body: str, reply_all: bool = False) -> Dict[str, Any]:
    try:
        messages = _get_outlook().GetNamespace("MAPI").GetDefaultFolder(6).Items
        messages.Sort("[ReceivedTime]", True)
        target_msg = next((m for i, m in enumerate(messages) if i + 1 == index), None)
        if not target_msg:
            return {"success": False, "error": f"Email at index {index} not found."}
        reply = target_msg.ReplyAll() if reply_all else target_msg.Reply()
        reply.Body = f"{reply_body}\n\n{reply.Body}"
        reply.Save()
        return {"success": True, "action": "reply_email", "to": target_msg.SenderEmailAddress, "subject": f"RE: {target_msg.Subject}", "details": f"Reply draft created for: {target_msg.Subject}"}
    except Exception as e:
        return {"success": False, "error": f"Failed to create reply: {e}"}
