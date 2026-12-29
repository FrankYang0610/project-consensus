"use client"

import Link from "next/link"
import { Plus } from "lucide-react"
import { Button } from "@/components/ui/button"
import { useI18n } from "@/hooks/use-i18n"
import { useApp } from "@/contexts/AppContext"

export default function CreateForumPostButton() {
  const { t } = useI18n()
  const { isLoggedIn, openLoginModal } = useApp()

  return (
    <div className="ml-auto lg:fixed lg:bottom-6 lg:right-6 lg:z-40">
      <Button
        asChild
        size="lg"
        className="rounded-full max-sm:h-10 max-sm:text-xs lg:px-5 lg:shadow-lg lg:hover:shadow-xl transition-shadow"
      >
        <Link
          href="/post/new"
          aria-label={t("post.create")}
          onClick={(e) => {
            if (!isLoggedIn) {
              e.preventDefault()
              openLoginModal()
            }
          }}
        >
          <Plus />
          <span>{t("post.create")}</span>
        </Link>
      </Button>
    </div>
  )
}


