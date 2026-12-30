"""
Email service using SendGrid

app/services/email_service.py
"""
import asyncio
import sendgrid
from html import escape
from sendgrid.helpers.mail import Mail, Email, To, Content
from app.core.config import settings
import logging
import secrets
from datetime import datetime
from typing import Iterable

from app.services.email_safety import SAFETY_LINE_HTML

logger = logging.getLogger(__name__)

class EmailService:
    def __init__(self):
        try:
            self.sg = sendgrid.SendGridAPIClient(api_key=settings.SENDGRID_API_KEY)
            self.from_email = Email(settings.SENDGRID_FROM_EMAIL, "Wano Team")
            self.is_configured = True
        except Exception as e:
            logger.warning(f"SendGrid not configured: {e}")
            self.is_configured = False

    def _generate_otp(self, length: int = 6) -> str:
        """Generate a cryptographically secure numeric OTP of the given length."""
        digits = "0123456789"
        return "".join(secrets.choice(digits) for _ in range(length))

    def _format_report_value(self, value: object) -> str:
        """Format report values for email output (HTML-escaped: these are
        user-controlled and interpolated into email HTML)."""
        if value is None:
            return "N/A"
        if isinstance(value, str) and not value.strip():
            return "N/A"
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S UTC")
        return escape(str(value))

    def _normalize_recipients(self, to_email: str | Iterable[str]) -> list[str]:
        """Normalize recipient list from a string or iterable."""
        if isinstance(to_email, str):
            return [email.strip() for email in to_email.split(",") if email.strip()]
        return [email.strip() for email in to_email if email and email.strip()]
    
    async def send_registration_otp(
        self,
        to_email: str,
        username: str | None = None,
        otp: str | None = None,
        expiry_minutes: int = 10
    ):
        """
        Send a 6-digit OTP to verify an email before registration.
        If `otp` is not provided, a secure 6-digit code will be generated and returned.
        Returns a tuple: (success: bool, otp: str)
        """
        otp_code = otp or self._generate_otp(6)
        greeting_name = escape(username or "there")

        if not self.is_configured:
            logger.warning("SendGrid not configured. Using OTP above for testing.")
            return True, otp_code

        # Code first, so it shows in the phone notification even when Gmail
        # files the email under Updates or Promotions.
        subject = f"{otp_code} is your Wano verification code"
        html_content = f"""
        <html>
            <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2 style="color: #333;">Verify your email</h2>
                <p>Hi {greeting_name},</p>
                <p>Use the following code to verify your email before registering:</p>
                <div style="text-align: center; margin: 24px 0;">
                    <div style="display: inline-block; font-size: 28px; letter-spacing: 6px; font-weight: bold; padding: 12px 20px; border: 1px dashed #ccc; border-radius: 8px;">
                        {otp_code}
                    </div>
                </div>
                <p style="color: #666;">For your security, do not share this code with anyone.</p>
                <p style="color: #999; font-size: 14px;">This code will expire in {expiry_minutes} minutes.</p>
                <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">
                <p style="color: #999; font-size: 12px;">If you didn't request this, you can safely ignore this email.</p>
                <p>Best regards,<br>The WanoApp Team</p>
                {SAFETY_LINE_HTML}
            </body>
        </html>
        """

        to_email_obj = To(to_email)
        content = Content("text/html", html_content)
        mail = Mail(self.from_email, to_email_obj, subject, content)

        try:
            response = await asyncio.to_thread(self.sg.send, mail)
            logger.info(f"Registration OTP sent to {to_email}. Status code: {response.status_code}")
            return True, otp_code
        except Exception as e:
            logger.error(f"Failed to send registration OTP: {str(e)}")
            return False, otp_code

    async def send_password_reset_otp(self, to_email: str, username: str, otp: str | None = None, expiry_minutes: int = 30):
        """
        Send a 6-digit OTP to the user for password reset.
        If `otp` is not provided, a secure 6-digit code will be generated and returned.
        Returns a tuple: (success: bool, otp: str)
        """
        # Prepare OTP
        otp_code = otp or self._generate_otp(6)

        if not self.is_configured:
            logger.warning("SendGrid not configured. Using OTP above for testing.")
            # Return True to avoid blocking flows in non-email environments
            return True, otp_code

        subject = f"{otp_code} is your Wano password reset code"
        html_content = f"""
        <html>
            <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2 style="color: #333;">Password reset request</h2>
                <p>Hi {escape(str(username or "there"))},</p>
                <p>Use the following one-time code to reset your password:</p>
                <div style="text-align: center; margin: 24px 0;">
                    <div style="display: inline-block; font-size: 28px; letter-spacing: 6px; font-weight: bold; padding: 12px 20px; border: 1px dashed #ccc; border-radius: 8px;">
                        {otp_code}
                    </div>
                </div>
                <p style="color: #666;">For your security, do not share this code with anyone.</p>
                <p style="color: #999; font-size: 14px;">This code will expire in {expiry_minutes} minutes.</p>
                <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">
                <p style="color: #999; font-size: 12px;">If you didn't request a password reset, you can safely ignore this email.</p>
                <p>Best regards,<br>The WanoApp Team</p>
                {SAFETY_LINE_HTML}
            </body>
        </html>
        """

        to_email_obj = To(to_email)
        content = Content("text/html", html_content)
        mail = Mail(self.from_email, to_email_obj, subject, content)

        try:
            response = await asyncio.to_thread(self.sg.send, mail)
            logger.info(f"Password reset OTP sent to {to_email}. Status code: {response.status_code}")
            return True, otp_code
        except Exception as e:
            logger.error(f"Failed to send password reset OTP: {str(e)}")
            return False, otp_code

    async def send_login_code(self, to_email: str, username: str, otp: str | None = None, expiry_minutes: int = 10):
        """A 6-digit code to sign in without a password. Returns (success, otp)."""
        otp_code = otp or self._generate_otp(6)
        if not self.is_configured:
            logger.warning("SendGrid not configured. Using OTP above for testing.")
            return True, otp_code

        subject = f"{otp_code} is your Wano sign-in code"
        html_content = f"""
        <html>
            <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2 style="color: #333;">Sign in to Wano</h2>
                <p>Hi {escape(str(username or "there"))},</p>
                <p>Enter this code in the Wano app to sign in:</p>
                <div style="text-align: center; margin: 24px 0;">
                    <div style="display: inline-block; font-size: 28px; letter-spacing: 6px; font-weight: bold; padding: 12px 20px; border: 1px dashed #ccc; border-radius: 8px;">
                        {otp_code}
                    </div>
                </div>
                <p style="color: #666;">Never share this code. Wano will never ask you for it.</p>
                <p style="color: #999; font-size: 14px;">This code will expire in {expiry_minutes} minutes.</p>
                <hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">
                <p style="color: #999; font-size: 12px;">If you didn't try to sign in, you can ignore this email: nobody can sign in without the code.</p>
                <p>Best regards,<br>The WanoApp Team</p>
                {SAFETY_LINE_HTML}
            </body>
        </html>
        """
        mail = Mail(self.from_email, To(to_email), subject, Content("text/html", html_content))
        try:
            response = await asyncio.to_thread(self.sg.send, mail)
            logger.info(f"Login code sent. Status code: {response.status_code}")
            return True, otp_code
        except Exception as e:
            logger.error(f"Failed to send login code: {str(e)}")
            return False, otp_code

    async def send_report_notification(
        self,
        to_email: str | Iterable[str],
        creator: dict,
        reporter: dict,
        video: dict,
        video_link: str
    ) -> bool:
        """Send a report notification email with creator, reporter, and video details."""
        recipients = self._normalize_recipients(to_email)
        if not recipients:
            logger.warning("Report notification email not sent: recipient email missing.")
            return False

        if not self.is_configured:
            logger.warning("SendGrid not configured. Skipping report notification email.")
            return True

        creator_username = self._format_report_value(creator.get("username"))
        creator_display_name = self._format_report_value(creator.get("display_name"))
        creator_email = self._format_report_value(creator.get("email"))
        creator_phone = self._format_report_value(creator.get("phone_number"))

        reporter_username = self._format_report_value(reporter.get("username"))
        reporter_display_name = self._format_report_value(reporter.get("display_name"))
        reporter_email = self._format_report_value(reporter.get("email"))
        reporter_phone = self._format_report_value(reporter.get("phone_number"))

        video_description = self._format_report_value(video.get("description"))
        video_link_safe = escape(str(video_link or ""), quote=True)

        subject = f"New report submitted by {reporter_display_name}"
        html_content = f"""
        <html>
            <body style="font-family: Arial, sans-serif; max-width: 680px; margin: 0 auto;">
                <h2 style="color: #333;">New video report submitted</h2>
                <p>A user has submitted a report. Details are below.</p>

                <h3 style="color: #333;">Video</h3>
                <table style="width: 100%; border-collapse: collapse; margin-bottom: 20px;">
                    <tr><td style="padding: 6px 0; font-weight: bold;">Description</td><td>{video_description}</td></tr>
                    <tr><td style="padding: 6px 0; font-weight: bold;">Link</td><td><a href="{video_link_safe}">{video_link_safe}</a></td></tr>
                </table>

                <h3 style="color: #333;">Creator</h3>
                <table style="width: 100%; border-collapse: collapse;">
                    <tr><td style="padding: 6px 0; font-weight: bold;">Username</td><td>{creator_username}</td></tr>
                    <tr><td style="padding: 6px 0; font-weight: bold;">Display name</td><td>{creator_display_name}</td></tr>
                    <tr><td style="padding: 6px 0; font-weight: bold;">Email</td><td>{creator_email}</td></tr>
                    <tr><td style="padding: 6px 0; font-weight: bold;">Phone</td><td>{creator_phone}</td></tr>
                </table>

                <h3 style="color: #333;">Reporter</h3>
                <table style="width: 100%; border-collapse: collapse;">
                    <tr><td style="padding: 6px 0; font-weight: bold;">Username</td><td>{reporter_username}</td></tr>
                    <tr><td style="padding: 6px 0; font-weight: bold;">Display name</td><td>{reporter_display_name}</td></tr>
                    <tr><td style="padding: 6px 0; font-weight: bold;">Email</td><td>{reporter_email}</td></tr>
                    <tr><td style="padding: 6px 0; font-weight: bold;">Phone</td><td>{reporter_phone}</td></tr>
                </table>

                <p style="color: #999; font-size: 12px; margin-top: 24px;">
                    This is an automated notification from WanoApp.
                </p>
            </body>
        </html>
        """

        try:
            for recipient in recipients:
                to_email_obj = To(recipient)
                content = Content("text/html", html_content)
                mail = Mail(self.from_email, to_email_obj, subject, content)
                response = await asyncio.to_thread(self.sg.send, mail)
                logger.info(
                    f"Report notification email sent to {recipient}. Status code: {response.status_code}"
                )
            return True
        except Exception as e:
            logger.error(f"Failed to send report notification email: {str(e)}")
            return False

email_service = EmailService()
