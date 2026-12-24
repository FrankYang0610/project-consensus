'use client';

import { useState, FormEvent, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { useHydrated } from '@/hooks/use-hydrated';
import { readResetLink } from '@/lib/reset-link';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { AlertCircle, Loader2, CheckCircle2 } from 'lucide-react';
import { useI18n } from '@/hooks/use-i18n';
import { SiteNavigation } from '@/components/SiteNavigation';
import Link from 'next/link';
import { apiPost } from '@/lib/api/api-utils';
import { accountErrors } from '@/lib/api/error-utils';
import { useApp } from '@/contexts/AppContext';

function ResetPasswordForm() {
  const { t } = useI18n();
  const router = useRouter();
  const { user, isLoading: authLoading } = useApp();

  const [{ uid, token, sessionId }] = useState(() => readResetLink(window.location));
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState(false);
  const invalidLink = !uid || !token || !sessionId;

  // Redirect if user is already logged in
  useEffect(() => {
    if (!authLoading && user) {
      router.push('/');
    }
  }, [authLoading, user, router]);

  useEffect(() => {
    // Remove credentials from the address bar and browser history.
    window.history.replaceState(window.history.state, '', window.location.pathname);
  }, []);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setError('');
    setSuccess(false);

    // Validate passwords match
    if (newPassword !== confirmPassword) {
      setError(t('auth.passwordReset.errorPasswordMismatch'));
      return;
    }

    // Validate password length
    if (newPassword.length < 8) {
      setError(t('validation.password.tooShort'));
      return;
    }

    try {
      setIsLoading(true);

      await apiPost('/api/accounts/password-reset/confirm/', {
        uid,
        token,
        session_id: sessionId,
        new_password: newPassword,
        new_password_confirm: confirmPassword,
      });

      setSuccess(true);
      
      // Redirect to home after 3 seconds
      setTimeout(() => {
        router.push('/');
      }, 3000);
    } catch (error) {
      setError(accountErrors(error, t).join(', '));
    } finally {
      setIsLoading(false);
    }
  };

  // Show invalid link message if no uid/token
  if (invalidLink) {
    return (
      <div className="min-h-screen flex flex-col">
        <SiteNavigation />
        <main className="flex-1 flex items-center justify-center p-4">
          <Card className="w-full max-w-md">
            <CardHeader className="text-center">
              <CardTitle>{t('auth.passwordReset.title')}</CardTitle>
            </CardHeader>
            <CardContent>
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{t('auth.passwordReset.errorInvalidLink')}</AlertDescription>
              </Alert>
              <div className="mt-4 text-center">
                <Link href="/forgot-password" className="text-sm text-primary hover:underline">
                  {t('auth.passwordReset.forgotPasswordTitle')}
                </Link>
              </div>
            </CardContent>
          </Card>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex flex-col">
      <SiteNavigation />
      <main className="flex-1 flex items-center justify-center p-4">
        <Card className="w-full max-w-md">
          <CardHeader className="text-center">
            <CardTitle>{t('auth.passwordReset.title')}</CardTitle>
            <CardDescription>
              {t('auth.passwordReset.resetPasswordDescription')}
            </CardDescription>
          </CardHeader>

          <CardContent>
            {/* Success Alert */}
            {success && (
              <Alert className="mb-4 border-green-200 bg-green-50 text-green-900">
                <CheckCircle2 className="h-4 w-4" />
                <AlertDescription>{t('auth.passwordReset.success')}</AlertDescription>
              </Alert>
            )}

            {/* Error Alert */}
            {error && (
              <Alert variant="destructive" className="mb-4">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <form onSubmit={handleSubmit}>
              <div className="flex flex-col gap-4">
                {/* New Password Input */}
                <div className="grid gap-2">
                  <Label htmlFor="new-password">{t('auth.passwordReset.newPassword')}</Label>
                  <Input
                    id="new-password"
                    type="password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    disabled={isLoading || success}
                    required
                    minLength={8}
                  />
                </div>

                {/* Confirm Password Input */}
                <div className="grid gap-2">
                  <Label htmlFor="confirm-password">
                    {t('auth.passwordReset.confirmNewPassword')}
                  </Label>
                  <Input
                    id="confirm-password"
                    type="password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    disabled={isLoading || success}
                    required
                    minLength={8}
                  />
                </div>

                {/* Password Requirements */}
                <div className="text-sm text-muted-foreground">
                  <p className="font-medium mb-1">{t('auth.passwordRequirements')}</p>
                  <ul className="list-disc list-inside space-y-1">
                    <li>{t('auth.passwordRequirement1')}</li>
                    <li>{t('auth.passwordRequirement2')}</li>
                    <li>{t('auth.passwordRequirement3')}</li>
                  </ul>
                </div>

                <Alert variant="warning" className="text-sm">
                  <AlertDescription>{t('auth.passwordPolyUWarning')}</AlertDescription>
                </Alert>

                {/* Submit Button */}
                <Button type="submit" disabled={isLoading || success} className="w-full">
                  {isLoading ? (
                    <>
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      {t('auth.passwordReset.resetting')}
                    </>
                  ) : (
                    t('auth.passwordReset.resetPassword')
                  )}
                </Button>

                {/* Back to Login */}
                <div className="text-center">
                  <Link href="/" className="text-sm text-primary hover:underline">
                    {t('auth.passwordReset.backToLogin')}
                  </Link>
                </div>
              </div>
            </form>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}

export default function ResetPasswordPage() {
  return useHydrated() ? <ResetPasswordForm /> : <div>Loading...</div>;
}
