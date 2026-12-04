import { appPath, siteUrl } from "./site-url.js";

export async function mountSignIn(
  host,
  { lang, params, api, options: opt, signup, onLogin },
) {
  if (!host) return;
  const t = (zh, en) => (lang === "en" ? en : zh);
  const link = (path) => siteUrl(lang === "en" ? path : "/zh" + path);
  const msg = (el, value) => {
    el.textContent = value;
  };
  if (!host.isConnected) return;
  const errors = {
    cancelled: t("已取消第三方登录。", "Provider sign-in was cancelled."),
    existing: t(
      "此邮箱已注册，请使用原来的方式登录。",
      "This email already has an account. Use its original sign-in method.",
    ),
    provider: t(
      "未能从登录服务取得已验证的邮箱，请重试。",
      "Could not confirm a verified email with the provider. Try again.",
    ),
  };
  const next = new URLSearchParams({
    lang,
    next: appPath(params.get("next") || "/dashboard"),
  });
  host.innerHTML =
    '<div class="signin-links"></div>' +
    (!signup && opt.login_code
      ? '<details class="recover-form" data-email-login><summary>' +
        t("用邮箱验证码登录", "Sign in with an email code") +
        "</summary><div></div></details>"
      : "") +
    (!signup
      ? '<details class="recover-form" data-recovery><summary>' +
        t("忘记密码？", "Forgot password?") +
        "</summary><div></div></details>"
      : "") +
    '<p role="status" class="signin-status"></p><small></small>';
  const group = host.querySelector(".signin-links");
  for (const provider of opt.providers) {
    const a = document.createElement("a");
    a.className = "wb-secondary";
    a.href = siteUrl("/api/auth/" + provider + "/start?" + next);
    const name = provider === "google" ? "Google" : "GitHub";
    a.textContent = t("使用 " + name + " 登录", "Continue with " + name);
    group.append(a);
  }
  const status = host.querySelector(".signin-status");
  if (errors[params.get("auth_error")])
    msg(status, errors[params.get("auth_error")]);
  host.querySelector("small").innerHTML =
    '<a data-nav href="' +
    link("/terms") +
    '">' +
    t("服务条款", "Terms") +
    '</a> · <a data-nav href="' +
    link("/privacy") +
    '">' +
    t("隐私说明", "Privacy") +
    "</a>";
  for (const details of host.querySelectorAll("details")) {
    const box = details.querySelector("div");
    const login = details.hasAttribute("data-email-login");
    if (!opt.recovery && !login) {
      box.innerHTML =
        t(
          "本站尚未启用找回邮件。可提交账户问题。",
          "Email recovery is unavailable. You can submit an account request.",
        ) +
        ' <a data-nav href="' +
        link("/contact") +
        '">' +
        t("联系支持", "Contact support") +
        "</a>";
      continue;
    }
    const endpoint = login ? "/api/auth/email/login/" : "/api/auth/recovery/";
    box.innerHTML =
      (login
        ? "<p>" +
          t(
            "使用已验证的邮箱。以前用密码注册的账号，可先通过下方的找回密码验证邮箱。",
            "Use a verified email. For an older password account, reset your password below to verify its address.",
          ) +
          "</p>"
        : "") +
      '<form class="wb-form"><label>' +
      t("注册邮箱", "Account email") +
      '<input name="email" type="email" required autocomplete="email" maxlength="254"></label><button class="wb-secondary" type="submit">' +
      t("发送验证码", "Send a code") +
      '</button></form><form class="wb-form" hidden><label>' +
      t("六位验证码", "Six-digit code") +
      '<input name="code" required maxlength="6" inputmode="numeric" pattern="[0-9]{6}" autocomplete="one-time-code"></label>' +
      (login
        ? ""
        : "<label>" +
          t("新密码", "New password") +
          '<input type="password" name="password" required minlength="8" maxlength="256" autocomplete="new-password"></label>') +
      '<button class="wb-primary">' +
      (login
        ? t("验证并登录", "Verify and sign in")
        : t("重置密码", "Reset password")) +
      "</button></form>";
    const [request, confirm] = box.querySelectorAll("form");
    let address = "";
    request.elements.email.oninput = () => {
      confirm.hidden = true;
      confirm.reset();
    };
    for (const form of [request, confirm]) {
      form.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const btn = form.querySelector("button");
        if (btn.disabled) return;
        btn.disabled = true;
        try {
          const values = Object.fromEntries(new FormData(form));
          if (form === request) {
            await api(endpoint + "request", { method: "POST", body: values });
            address = values.email;
            if (address !== request.elements.email.value) return;
            confirm.reset();
            confirm.hidden = false;
            msg(
              status,
              t(
                "符合条件的邮箱会收到验证码，十分钟内有效。",
                "Eligible addresses receive a code valid for ten minutes.",
              ),
            );
            confirm.elements.code.focus();
          } else {
            await api(endpoint + "confirm", {
              method: "POST",
              body: { ...values, email: address },
            });
            confirm.reset();
            confirm.hidden = true;
            details.open = false;
            if (login) {
              if (host.isConnected) await onLogin();
            } else {
              msg(
                status,
                t(
                  "密码已更新，请使用新密码登录。",
                  "Password updated. Sign in with your new password.",
                ),
              );
            }
          }
        } catch (err) {
          msg(status, err.message);
        } finally {
          btn.disabled = false;
        }
      });
    }
  }
}
