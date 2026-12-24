"use client";

import { useState } from "react";
import Image from "next/image";
import Link from "next/link";
import { allowedImage, webUrl } from "@/lib/links";
import { cn } from "@/lib/utils";

type AvatarProps = {
  name: string;
  src?: string;
  size: number;
  className?: string;
  initialsLength?: number;
};

export function Avatar({ name, src, size, className, initialsLength = 1 }: AvatarProps) {
  const [failed, setFailed] = useState<string>();
  const url = webUrl(src);
  // Some teacher records carry initials in the avatar field.
  const initials = src && !url && /^[\p{L}]{1,4}$/u.test(src)
    ? src
    : name.trim().split(/\s+/).slice(0, initialsLength).map(part => part[0]).join("").toUpperCase();
  return (
    <span className={cn("inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-muted font-medium text-muted-foreground", className)}>
      {url && src !== failed ? (
        <Image
          src={url.href} alt={name} width={size} height={size}
          className="w-full h-full object-cover" referrerPolicy="no-referrer"
          unoptimized={url.origin !== "https://image.polyu.life"} onError={() => setFailed(src)}
        />
      ) : initials}
    </span>
  );
}

type UserAvatarProps = {
  name: string;
  avatarUrl?: string;
  userId?: string;
  isAnonymous?: boolean;
  size?: number;
  className?: string;
};

export function UserAvatar({ name, avatarUrl, userId, isAnonymous, size = 40, className }: UserAvatarProps) {
  const avatar = (
    <Avatar
      name={isAnonymous ? "?" : name} src={isAnonymous ? undefined : allowedImage(avatarUrl)} size={size}
      className={cn("size-10 text-sm", !isAnonymous && "transition-transform group-hover:scale-105 group-hover:ring-2 group-hover:ring-primary/30", className)}
    />
  );
  return isAnonymous || !userId ? avatar : (
    <Link prefetch={false} href={'/user/' + userId} className="block rounded-full focus-visible:ring-2" onClick={e => e.stopPropagation()}>
      {avatar}
    </Link>
  );
}
