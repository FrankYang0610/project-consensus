'use client';

import { useState } from 'react';
import { useApp } from '@/contexts/AppContext';
import { accountErrors } from '@/lib/api/error-utils';
import { useI18n } from '@/hooks/use-i18n';
import { SessionPrompt } from '@/components/SessionPrompt';
import { SiteNavigation } from '@/components/SiteNavigation';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { ChevronDown, Loader2, Info } from 'lucide-react';
import { Checkbox } from '@/components/ui/checkbox';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import type { Language, User } from '@/types';
import { updateProfile, updatePrivacySettings, changePassword } from '@/lib/api/user-profile';
import { validateNickname } from '@/lib/utils';
import { AvatarUpload } from '@/components/AvatarUpload';

type PrivacySettings = {
  showForumPostsPublicly: boolean;
  showForumPostCommentsPublicly: boolean;
  showCourseReviewsPublicly: boolean;
};

export default function SettingsPage() {
  const { user } = useApp();
  const { t } = useI18n();
  if (user) return <SettingsForm key={user.id} user={user} />;

  return (
    <>
      <SiteNavigation />
      <SessionPrompt title={t('settings.title')} message={t('settings.requireLogin')} />
    </>
  );
}

function SettingsForm({ user }: { user: User }) {
  const { t, language, changeLanguage } = useI18n();
  const { updateUser } = useApp();

  // Profile form
  const [nickname, setNickname] = useState(user.nickname);
  const [avatarUrl, setAvatarUrl] = useState(user.avatar || '');
  const [pronouns, setPronouns] = useState<string>(user.pronouns || '');
  const [avatarUploading, setAvatarUploading] = useState(false);
  const [profileSaving, setProfileSaving] = useState(false);
  const [profileMsg, setProfileMsg] = useState<string | null>(null);
  const [profileErr, setProfileErr] = useState<string | null>(null);

  // Password form
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [pwdSaving, setPwdSaving] = useState(false);
  const [pwdMsg, setPwdMsg] = useState<string | null>(null);
  const [pwdErrors, setPwdErrors] = useState<string[]>([]);

  // Privacy form
  const [privacy, setPrivacy] = useState<PrivacySettings>({
    showForumPostsPublicly: user.showForumPostsPublicly ?? true,
    showForumPostCommentsPublicly: user.showForumPostCommentsPublicly ?? true,
    showCourseReviewsPublicly: user.showCourseReviewsPublicly ?? true,
  });
  const [privacySaving, setPrivacySaving] = useState(false);
  const [privacyMsg, setPrivacyMsg] = useState<string | null>(null);
  const [privacyErr, setPrivacyErr] = useState<string | null>(null);

  // Checkbox ids to improve a11y linking via htmlFor/aria-describedby
  const checkboxIds = {
    showForumPostsPublicly: 'privacy-showForumPostsPublicly',
    showForumPostCommentsPublicly: 'privacy-showForumPostCommentsPublicly',
    showCourseReviewsPublicly: 'privacy-showCourseReviewsPublicly',
  } as const;


  // Language options (keep in sync with SiteNavigation)
  const languageOptions = [
    { code: 'zh-HK' as Language, name: '繁體中文' },
    { code: 'zh-CN' as Language, name: '简体中文' },
    { code: 'en-US' as Language, name: 'English' },
  ];

  const getCurrentLanguage = () =>
    languageOptions.find((l) => l.code === language) || languageOptions[0];

  const cooldown = (user.daysUntilNextUpdate ?? 0) > 0;

  const handleSaveProfile = async () => {
    setProfileErr(null);
    setProfileMsg(null);

    const validation = validateNickname(nickname);
    if (nickname !== user.nickname && !validation.isValid) {
      setProfileErr(t(validation.error || 'settings.profile.saveFailed'));
      return;
    }

    setProfileSaving(true);
    try {
      const resp = await updateProfile({
        nickname: nickname === user.nickname ? undefined : validation.sanitizedValue,
        avatar_url: avatarUrl === (user.avatar ?? '') ? undefined : avatarUrl,
        pronouns: pronouns === (user.pronouns ?? '') ? undefined : pronouns,
      });

      // Update local user from backend response
      updateUser({
        nickname: resp.user.nickname,
        avatar: resp.user.avatar,
        pronouns: resp.user.pronouns,
        lastProfileUpdatedAt: resp.user.lastProfileUpdatedAt,
        daysUntilNextUpdate: resp.user.daysUntilNextUpdate
      });
      setNickname(resp.user.nickname);
      setProfileMsg(t('settings.profile.saved'));
    } catch (error) {
      setProfileErr(accountErrors(error, t).join(', '));
    } finally {
      setProfileSaving(false);
    }
  };

  const handleChangePassword = async () => {
    setPwdErrors([]);
    setPwdMsg(null);

    if (!newPassword || newPassword !== confirmPassword) {
      setPwdErrors([t('settings.account.passwordMismatch')]);
      return;
    }

    setPwdSaving(true);
    try {
      await changePassword({
        current_password: currentPassword,
        new_password: newPassword,
        new_password_confirm: confirmPassword,
      });
      setPwdMsg(t('settings.account.changed'));
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
    } catch (error) {
      setPwdErrors(accountErrors(error, t));
    } finally {
      setPwdSaving(false);
    }
  };

  const handleSavePrivacy = async () => {
    setPrivacyErr(null);
    setPrivacyMsg(null);
    setPrivacySaving(true);
    try {
      // Save the new privacy settings to backend
      const resp = await updatePrivacySettings({
        show_forum_posts_publicly: privacy.showForumPostsPublicly,
        show_forum_post_comments_publicly: privacy.showForumPostCommentsPublicly,
        show_course_reviews_publicly: privacy.showCourseReviewsPublicly,
      });

      // Update local user from backend response
      updateUser({
        showForumPostsPublicly: resp.user.showForumPostsPublicly,
        showForumPostCommentsPublicly: resp.user.showForumPostCommentsPublicly,
        showCourseReviewsPublicly: resp.user.showCourseReviewsPublicly
      });

      setPrivacyMsg(t('settings.privacy.saved'));
    } catch (error) {
      setPrivacyErr(accountErrors(error, t).join(', '));
    } finally {
      setPrivacySaving(false);
    }
  };

  return (
    <>
      <SiteNavigation />
      <div className="min-h-screen bg-background">
        <main className="max-w-3xl mx-auto px-4 py-10">
          <div className="flex items-start justify-between mb-2">
            <h1 className="text-2xl font-semibold">{t('settings.title')}</h1>
            <Button asChild variant="outline" size="sm">
              <a href="/profile">{t('settings.actions.viewProfile')}</a>
            </Button>
          </div>
          <p className="text-muted-foreground mb-8">{t('settings.subtitle')}</p>

      {/* Profile Section */}
      <Card className="mb-6">
        <CardHeader>
          <CardTitle>{t('settings.profile.title')}</CardTitle>
          <CardDescription>{t('settings.profile.desc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {profileErr && (
            <Alert variant="destructive"><AlertDescription>{profileErr}</AlertDescription></Alert>
          )}
          {profileMsg && (
            <Alert><AlertDescription>{profileMsg}</AlertDescription></Alert>
          )}

          <div className="grid gap-2">
            <Label htmlFor="nickname">{t('settings.profile.nickname')}</Label>
            <Input
              id="nickname"
              value={nickname}
              onChange={(e) => setNickname(e.target.value)}
              placeholder="Alice"
              maxLength={15}
              disabled={profileSaving || cooldown}
            />
            <p className="text-sm text-muted-foreground">
              {nickname.trim().length}/15 {t('validation.nickname.characters')}
            </p>
            {/* Nickname update restriction info / 昵称修改限制提示 */}
            {cooldown && (
              <p className="text-sm text-muted-foreground">
                {t('settings.profile.canUpdateIn', { days: user.daysUntilNextUpdate })}
              </p>
            )}
            {/* Last updated info / 最后更新信息 */}
            {user.lastProfileUpdatedAt && (
              <p className="text-sm text-muted-foreground">
                {t('settings.profile.lastUpdated')}: {new Date(user.lastProfileUpdatedAt).toLocaleDateString()}
              </p>
            )}
          </div>

          <div className="grid gap-2">
            <Label>{t('settings.profile.avatarUrl')}</Label>
            <AvatarUpload
              currentAvatar={avatarUrl}
              onUploadSuccess={setAvatarUrl}
              uploading={avatarUploading}
              setUploading={setAvatarUploading}
              disabled={profileSaving}
            />
          </div>

          <div className="grid gap-2">
            <div className="inline-flex items-center gap-2">
              <Label htmlFor="pronouns">{t('settings.profile.pronouns')}</Label>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label="Pronouns info"
                    className="h-6 w-6 p-0 text-muted-foreground"
                  >
                    <Info className="h-4 w-4" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent side="right" align="start" sideOffset={4} className="w-64">
                  <div className="p-2 text-xs text-muted-foreground">
                    {t('pronouns.info')}
                  </div>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
            <Input
              id="pronouns"
              disabled={profileSaving}
              placeholder="e.g., she/her, he/him, they/them"
              value={pronouns}
              onChange={(e) => setPronouns(e.target.value)}
            />
          </div>

          <div className="pt-2">
            <Button
              onClick={handleSaveProfile}
              disabled={profileSaving || avatarUploading}
            >
              {profileSaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {t('settings.actions.saveProfile')}
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Preferred Language Section */}
      <Card className="mb-6">
        <CardHeader>
          <CardTitle>{t('settings.language.title')}</CardTitle>
          <CardDescription>{t('settings.language.desc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center gap-3">
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="sm" className="flex items-center gap-2 h-9 px-3">
                  <span className="text-sm">{getCurrentLanguage().name}</span>
                  <ChevronDown size={12} className="opacity-50" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-40">
                {languageOptions.map((langOption) => (
                  <DropdownMenuItem
                    key={langOption.code}
                    onClick={() => changeLanguage(langOption.code)}
                    className={
                      language === langOption.code ? 'bg-accent text-accent-foreground' : ''
                    }
                  >
                    <span className="text-sm">{langOption.name}</span>
                    {language === langOption.code && (
                      <span className="ml-auto text-xs">✓</span>
                    )}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
            <span className="text-xs text-muted-foreground">{t('settings.language.hint')}</span>
          </div>
        </CardContent>
      </Card>

      {/* Account Security Section */}
      <Card className="mb-6">
        <CardHeader>
          <CardTitle>{t('settings.account.title')}</CardTitle>
          <CardDescription>{t('settings.account.desc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {pwdErrors.length > 0 && (
            <Alert variant="destructive">
              <AlertDescription>
                {pwdErrors.length === 1 ? (
                  pwdErrors[0]
                ) : (
                  <ul className="list-disc list-inside space-y-1">
                    {pwdErrors.map((msg, idx) => (
                      <li key={idx}>{msg}</li>
                    ))}
                  </ul>
                )}
              </AlertDescription>
            </Alert>
          )}
          {pwdMsg && (
            <Alert><AlertDescription>{pwdMsg}</AlertDescription></Alert>
          )}

          <div className="grid gap-2">
            <Label htmlFor="currentPassword">{t('settings.account.currentPassword')}</Label>
            <Input
              id="currentPassword"
              type="password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="newPassword">{t('settings.account.newPassword')}</Label>
            <Input
              id="newPassword"
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="confirmPassword">{t('settings.account.confirmPassword')}</Label>
            <Input
              id="confirmPassword"
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
            />
          </div>

          <Alert variant="warning">
            <AlertDescription>{t('auth.passwordPolyUWarning')}</AlertDescription>
          </Alert>

          <div className="pt-2">
            <Button onClick={handleChangePassword} disabled={pwdSaving}>
              {pwdSaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {t('settings.actions.changePassword')}
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Privacy Section */}
      <Card>
        <CardHeader>
          <CardTitle>{t('settings.privacy.title')}</CardTitle>
          <CardDescription>{t('settings.privacy.desc')}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {privacyErr && (
            <Alert variant="destructive"><AlertDescription>{privacyErr}</AlertDescription></Alert>
          )}
          {privacyMsg && (
            <Alert><AlertDescription>{privacyMsg}</AlertDescription></Alert>
          )}

          <div className="flex items-start gap-3">
            <Checkbox
              disabled={privacySaving}
              id={checkboxIds.showForumPostsPublicly}
              className="mt-1"
              checked={privacy.showForumPostsPublicly}
              aria-describedby={`${checkboxIds.showForumPostsPublicly}-desc`}
              onCheckedChange={(checked) =>
                setPrivacy({ ...privacy, showForumPostsPublicly: checked === true })
              }
            />
            <div>
              <Label htmlFor={checkboxIds.showForumPostsPublicly} className="font-medium text-sm">
                {t('settings.privacy.items.showForumPostsPublicly.title')}
              </Label>
              <p id={`${checkboxIds.showForumPostsPublicly}-desc`} className="text-xs text-muted-foreground">
                {t('settings.privacy.items.showForumPostsPublicly.desc')}
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3">
            <Checkbox
              disabled={privacySaving}
              id={checkboxIds.showForumPostCommentsPublicly}
              className="mt-1"
              checked={privacy.showForumPostCommentsPublicly}
              aria-describedby={`${checkboxIds.showForumPostCommentsPublicly}-desc`}
              onCheckedChange={(checked) =>
                setPrivacy({ ...privacy, showForumPostCommentsPublicly: checked === true })
              }
            />
            <div>
              <Label htmlFor={checkboxIds.showForumPostCommentsPublicly} className="font-medium text-sm">
                {t('settings.privacy.items.showForumPostCommentsPublicly.title')}
              </Label>
              <p id={`${checkboxIds.showForumPostCommentsPublicly}-desc`} className="text-xs text-muted-foreground">
                {t('settings.privacy.items.showForumPostCommentsPublicly.desc')}
              </p>
            </div>
          </div>

          <div className="flex items-start gap-3">
            <Checkbox
              disabled={privacySaving}
              id={checkboxIds.showCourseReviewsPublicly}
              className="mt-1"
              checked={privacy.showCourseReviewsPublicly}
              aria-describedby={`${checkboxIds.showCourseReviewsPublicly}-desc`}
              onCheckedChange={(checked) =>
                setPrivacy({ ...privacy, showCourseReviewsPublicly: checked === true })
              }
            />
            <div>
              <Label htmlFor={checkboxIds.showCourseReviewsPublicly} className="font-medium text-sm">
                {t('settings.privacy.items.showCourseReviewsPublicly.title')}
              </Label>
              <p id={`${checkboxIds.showCourseReviewsPublicly}-desc`} className="text-xs text-muted-foreground">
                {t('settings.privacy.items.showCourseReviewsPublicly.desc')}
              </p>
            </div>
          </div>

          <div className="pt-2">
            <Button onClick={handleSavePrivacy} disabled={privacySaving}>
              {privacySaving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
              {t('settings.actions.savePrivacy')}
            </Button>
          </div>
        </CardContent>
      </Card>
        </main>
      </div>
    </>
  );
}
