"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { Eye, EyeOff, LoaderCircle, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Brand } from "@/components/shell";
import { Button, Failure, Field, Result, useResource } from "@/components/ui";
import { api, type Schema } from "@/lib/api";

function authSchema(register: boolean, minimum: number) {
  return z.object({
    email: z.email("Enter a valid email address").max(320),
    password: z.string().min(register ? minimum : 1, register ? `Use at least ${minimum} characters` : "Enter your password").max(256),
    display_name: register ? z.string().trim().min(1, "Enter your name").max(100) : z.string(),
    confirmation: z.string(),
  }).refine((input) => !register || input.password === input.confirmation, { path: ["confirmation"], message: "Passwords do not match" });
}

export function AuthPage({ register = false, registered = false }: { register?: boolean; registered?: boolean }) {
  const options = useResource<Schema<"AuthenticationOptions">>("/api/v1/auth/options");
  return <main className="auth-layout">
    <div className="auth-identity"><Brand /><div>
      <ShieldCheck size={34} aria-hidden="true" />
      <h2>Own your data pipeline.</h2>
      <p>Configure scraping, monitor executions, and review selector repairs from your local workspace.</p>
    </div></div>
    <div className="auth-content"><div className="auth-form">
      <div className="auth-mobile-brand"><Brand /></div>
      <h1>{register ? "Create your account" : "Sign in to CrawlMind"}</h1>
      <p>{register ? "Set up your scraping workspace." : "Access your jobs, records, and recovery history."}</p>
      {registered && <p className="notice" role="status">Account created. You can sign in now.</p>}
      <Result resource={options}>{(config) => register && !config.registration_enabled
        ? <div className="notice"><strong>Registration is closed.</strong><p>Contact the workspace administrator for an account.</p></div>
        : <AuthForm register={register} minimum={config.minimum_password_length} />}</Result>
      <p className="auth-alternative">{register ? <>Already have an account? <Link href="/login">Sign in</Link></>
        : options.data?.registration_enabled
          ? <>New to CrawlMind? <Link href="/register">Register</Link></> : null}</p>
    </div></div>
  </main>;
}

function AuthForm({ register, minimum }: { register: boolean; minimum: number }) {
  const [visible, setVisible] = useState(false);
  const form = useForm({ resolver: zodResolver(authSchema(register, minimum)), defaultValues: {
    email: "", password: "", display_name: "", confirmation: "",
  } });
  const mutation = useMutation({
    mutationFn: (values: z.infer<ReturnType<typeof authSchema>>) => api<Schema<"UserView">>(
      register ? "/api/v1/auth/register" : "/api/v1/auth/login",
      { method: "POST", body: register ? { display_name: values.display_name, email: values.email, password: values.password }
        : { email: values.email, password: values.password } },
    ),
    onSuccess: () => window.location.assign(register ? "/login?registered=1" : "/dashboard"),
  });
  const errors = form.formState.errors;
  return <form className="form-stack" onSubmit={form.handleSubmit((values) => mutation.mutate(values))} noValidate>
    {mutation.error && <Failure error={mutation.error} />}
    {register && <Field label="Display name"><input autoComplete="name" {...form.register("display_name")} aria-invalid={!!errors.display_name} />
      {errors.display_name && <small className="field-error" role="alert">{errors.display_name.message}</small>}</Field>}
    <Field label="Email"><input type="email" autoComplete="email" {...form.register("email")} aria-invalid={!!errors.email} />
      {errors.email && <small className="field-error" role="alert">{errors.email.message}</small>}</Field>
    <Field label="Password" hint={register ? `At least ${minimum} characters` : undefined}>
      <div className="password-input"><input aria-label="Password" type={visible ? "text" : "password"} autoComplete={register ? "new-password" : "current-password"}
        {...form.register("password")} aria-invalid={!!errors.password} />
        <Button variant="ghost" aria-label={visible ? "Hide password" : "Show password"} onClick={() => setVisible(!visible)}>
          {visible ? <EyeOff size={17} /> : <Eye size={17} />}
        </Button></div>
      {errors.password && <small className="field-error" role="alert">{errors.password.message}</small>}
    </Field>
    {register && <Field label="Confirm password"><input type="password" autoComplete="new-password" {...form.register("confirmation")} aria-invalid={!!errors.confirmation} />
      {errors.confirmation && <small className="field-error" role="alert">{errors.confirmation.message}</small>}</Field>}
    <Button type="submit" disabled={mutation.isPending}>{mutation.isPending && <LoaderCircle className="animate-spin" size={16} />}
      {register ? "Create account" : "Sign in"}</Button>
  </form>;
}
