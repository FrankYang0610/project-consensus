'use client';

import { useState, useRef, type ChangeEvent } from 'react';
import { Loader2, Upload, X } from 'lucide-react';
import { UserAvatar } from '@/components/Avatar';
import { Button } from '@/components/ui/button';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { useI18n } from '@/hooks/use-i18n';
import { uploadImage } from '@/lib/api/api-utils';

const imageTypes = ['image/jpeg', 'image/png', 'image/gif', 'image/webp'];

interface AvatarUploadProps {
  currentAvatar: string;
  onUploadSuccess: (url: string) => void;
  uploading: boolean;
  setUploading: (uploading: boolean) => void;
  disabled: boolean;
}

export function AvatarUpload({ currentAvatar, onUploadSuccess, uploading, setUploading, disabled }: AvatarUploadProps) {
  const { t } = useI18n();
  const [error, setError] = useState<string>();
  const input = useRef<HTMLInputElement>(null);

  async function selectFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    event.target.value = '';
    if (!imageTypes.includes(file.type) || file.size > 5 * 1024 * 1024) {
      setError('settings.profile.avatarHint');
      return;
    }

    setError(undefined);
    setUploading(true);
    try {
      const { url } = await uploadImage(file, 'avatars');
      onUploadSuccess(url);
    } catch {
      setError('settings.profile.uploadFailed');
    } finally {
      setUploading(false);
    }
  }

  return (
    <div>
      <div className="flex flex-col items-start gap-4 sm:flex-row">
        <div className="relative">
          <UserAvatar name="?" avatarUrl={currentAvatar} size={96} className="size-24 text-4xl" />
          {currentAvatar && (
            <button
              onClick={() => { setError(undefined); onUploadSuccess(''); }}
              className="absolute -top-1 -right-1 bg-destructive text-destructive-foreground rounded-full p-1"
              disabled={disabled || uploading}
              aria-label={t('settings.profile.removeAvatar')}
              type="button"
            >
              <X className="size-4" />
            </button>
          )}
        </div>
        <div className="flex-1">
          <input ref={input} type="file" accept={imageTypes.join(',')} onChange={selectFile} hidden disabled={disabled || uploading} />
          <Button
            type="button" variant="outline" aria-describedby="avatar-upload-hint"
            onClick={() => input.current?.click()} disabled={disabled || uploading}
          >
            {uploading ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />}
            {t(uploading ? 'settings.profile.uploading' : 'settings.profile.uploadAvatar')}
          </Button>
          <p id="avatar-upload-hint" className="text-xs text-muted-foreground mt-1">
            {t('settings.profile.avatarHint')} {t('common.imageUploadNotice')}
          </p>
        </div>
      </div>
      {error && <Alert variant="destructive" className="mt-4"><AlertDescription>{t(error)}</AlertDescription></Alert>}
    </div>
  );
}
