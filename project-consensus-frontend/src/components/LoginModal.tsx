'use client';

import { useRouter } from 'next/navigation';
import { useState, FormEvent } from 'react';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Loader2, AlertCircle } from 'lucide-react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { useApp } from '@/contexts/AppContext';
import { type LoginSuccessResponse } from '@/types';
import { apiPost } from '@/lib/api/api-utils';
import { accountErrors } from '@/lib/api/error-utils';
import { useI18n } from '@/hooks/use-i18n';
import { cn } from '@/lib/utils';

/**
 * 登录模态框属性 / Login modal props
 */
export interface LoginModalProps {
  className?: string; // 自定义CSS类名（可选） / Custom CSS class name (optional)
  onLoginSuccess?: (user: import('@/types/user').User) => void; // 登录成功回调（可选） / Login success callback (optional)
}

export function LoginModal({ className, onLoginSuccess }: LoginModalProps) {
  const { t } = useI18n();
  const router = useRouter();
  // Auth context
  const { closeLoginModal, loginModalOpen, announceSessionChange } = useApp();

  // State management
  const [usernameOrEmail, setUsernameOrEmail] = useState('');
  const [password, setPassword] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState('');

  const handleClose = () => {
    setPassword('');
    setError('');
    closeLoginModal();
  };

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError('');
    setIsLoading(true);
    try {
      const { user } = await apiPost<LoginSuccessResponse>('/api/accounts/login/', {
        username_or_email: usernameOrEmail.trim(),
        password,
      });
      announceSessionChange();
      onLoginSuccess?.(user);
      // Refresh user-specific lists and discard anonymous caches in one navigation.
      window.location.reload();
    } catch (error) {
      setError(accountErrors(error, t).join(', '));
    } finally {
      setIsLoading(false);
    }
  };

  const handleForgotPassword = () => {
    // Navigate to forgot password page
    handleClose();
    router.push('/forgot-password');
  };

  // Sign up handling
  const handleSignUp = () => {
    handleClose();
    router.push('/register');
  };

  const LoginBody = (
    <Card className="border-0 shadow-none rounded-none">
          <CardHeader className="text-center">
            <CardTitle>{t('auth.welcomeBack')}</CardTitle>
            <CardDescription>
              {t('auth.loginDescription')}
            </CardDescription>
          </CardHeader>

          <CardContent>
            {/* Error Alert */}
            {error && (
              <Alert variant="destructive" className="mb-4">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <form onSubmit={handleSubmit}>
              <div className="flex flex-col gap-4">
                {/* Username or Email Input */}
                <div className="grid gap-2">
                  <Label htmlFor="usernameOrEmail">{t('auth.usernameOrEmail')}</Label>
                  <Input
                    id="usernameOrEmail"
                    autoComplete="username"
                    type="text"
                    placeholder={t('auth.usernameOrEmailPlaceholder')}
                    value={usernameOrEmail}
                    onChange={(e) => setUsernameOrEmail(e.target.value)}
                    disabled={isLoading}
                    required
                  />
                </div>

                {/* Password Input */}
                <div className="grid gap-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Label htmlFor="password">{t('auth.password')}</Label>
                    <button
                      type="button"
                      onClick={handleForgotPassword}
                      className="text-sm text-muted-foreground underline-offset-4 hover:underline"
                    >
                      {t('auth.forgotPassword')}
                    </button>
                  </div>
                  <Input
                    id="password"
                    autoComplete="current-password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    disabled={isLoading}
                    required
                  />
                </div>

                {/* Login Button inside the form to trigger submit */}
                <Button
                  type="submit"
                  className="w-full"
                  disabled={isLoading}
                >
                  {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  {t('auth.login')}
                </Button>
              </div>
            </form>
          </CardContent>

          <CardFooter className="flex-col gap-3">
            {/* Register Link */}
            <div className="text-center text-sm text-muted-foreground">
              {t('auth.dontHaveAccount')}{' '}
              <button
                type="button"
                onClick={handleSignUp}
                className="underline underline-offset-4 hover:text-primary"
              >
                {t('auth.signUp')}
              </button>
            </div>
          </CardFooter>
        </Card>
  );

  return (
    <Dialog open={loginModalOpen} onOpenChange={(open) => !open && handleClose()}>
      <DialogContent className={cn("p-0 sm:max-w-sm rounded-xl", className)}>
        <DialogTitle className="sr-only">{t('auth.login')}</DialogTitle>
        {LoginBody}
      </DialogContent>
    </Dialog>
  );
}
