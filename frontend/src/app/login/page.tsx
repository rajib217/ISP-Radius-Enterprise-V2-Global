import { LoginForm } from "./login-form";

export const metadata = {
  title: "Operator sign in | ISP RADIUS Enterprise",
  robots: { index: false, follow: false },
};

export default function LoginPage() {
  return (
    <main className="relative grid min-h-screen place-items-center overflow-hidden bg-base-200 px-4 py-10" data-theme="radiuslight">
      <div className="pointer-events-none absolute inset-0 soft-grid opacity-60" />
      <div className="pointer-events-none absolute -left-32 -top-40 size-[28rem] rounded-full bg-primary/10 blur-3xl" />
      <div className="pointer-events-none absolute -bottom-40 -right-24 size-[30rem] rounded-full bg-accent/10 blur-3xl" />
      <LoginForm />
    </main>
  );
}
