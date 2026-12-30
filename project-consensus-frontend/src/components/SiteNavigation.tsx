'use client';

import {
  NavigationMenu,
  NavigationMenuContent,
  NavigationMenuItem,
  NavigationMenuLink,
  NavigationMenuList,
  NavigationMenuTrigger,
  navigationMenuTriggerStyle,
} from '@/components/ui/navigation-menu';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import Link from 'next/link';
import { forwardRef, useState } from 'react';
import { useI18n } from '@/hooks/use-i18n';
import { Menu, X, ChevronDown, ArrowLeft } from 'lucide-react';
import Image from "next/image";
//Local Components
import { SearchBar } from './SearchBar';
import { UserMenu } from './UserMenu';
import { useApp } from '@/contexts/AppContext';
import { Language } from '@/types';
import { ThemeToggle } from './ThemeToggle';
import { NotificationBell } from './NotificationBell';


/**
 * Language options configuration
 * Contains language codes and their display names
 */
const languageOptions = [
  {
    code: 'zh-HK' as Language,
    name: '繁體中文',
  },
  {
    code: 'zh-CN' as Language,
    name: '简体中文',
  },
  {
    code: 'en-US' as Language,
    name: 'English',
  },
];

/**
 * ListItem Component - Renders individual items in dropdown menus
 * Uses forwardRef to support Radix UI's internal ref forwarding
 */
interface ListItemProps {
  className?: string;
  title: string;
  children: React.ReactNode;
  href: string;
  target?: string;
  rel?: string;
}

const ListItem = forwardRef<HTMLAnchorElement, ListItemProps>(
  ({ className, title, children, ...props }, ref) => {
    return (
      <li>
        <NavigationMenuLink asChild>
          <a
            ref={ref}
            className={cn(
              // Base styles: block element, rounded corners, padding, transition effects
              'block select-none space-y-1 rounded-md p-4 leading-none no-underline outline-none transition-colors',
              // Hover and focus states: change background and text color
              'hover:bg-accent hover:text-accent-foreground focus:bg-accent focus:text-accent-foreground',
              className
            )}
            {...props}
          >
            {/* Menu item title - larger font and bold */}
            <div className="text-base font-medium leading-none">{title}</div>
            {/* Menu item description - smaller font and muted color */}
            <p className="line-clamp-2 text-sm leading-snug text-muted-foreground mt-2">
              {children}
            </p>
          </a>
        </NavigationMenuLink>
      </li>
    );
  }
);
ListItem.displayName = 'ListItem';

/**
 * Custom navigation menu trigger styles
 * Extends default styles with increased height, padding, and font size
 */
const customNavigationMenuTriggerStyle = () => cn(
  navigationMenuTriggerStyle(),
  "h-12 px-3 @min-[96rem]:px-6 text-base font-medium"
);

/**
 * SiteNavigation - Main navigation bar component
 * Includes both desktop and mobile navigation solutions
 */
interface SiteNavigationProps {
  showBackButton?: boolean;
  onBackClick?: () => void;
}

export function SiteNavigation({ showBackButton = false, onBackClick }: SiteNavigationProps = {}) {
  // i18n translation and language management
  const { t, language, changeLanguage } = useI18n();

  // Auth状态 / Auth status
  const { isLoggedIn, isLoading, openLoginModal, sessionError, retrySession } = useApp();
  const accountMenu = isLoggedIn ? <UserMenu /> : (
    <Button variant="outline" size="sm" className="max-md:min-h-10" onClick={sessionError ? retrySession : openLoginModal}>
      {sessionError ? t('common.loadFailedRetry') : t('auth.login')}
    </Button>
  );

  // Controls mobile menu open/close state
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);

  const closeMobileMenu = () => setIsMobileMenuOpen(false);

  // Controls mobile dropdown expansion states
  // Uses object to store multiple dropdown states
  const [mobileDropdowns, setMobileDropdowns] = useState({
    courses: false,
    more: false,
    language: false,
  });

  /**
   * Toggle specific mobile dropdown open/close state
   * @param {'courses' | 'more' | 'language'} key - Dropdown identifier ('courses', 'more', 'language')
   */
  const toggleMobileDropdown = (key: 'courses' | 'more' | 'language') => {
    setMobileDropdowns(prev => ({
      ...prev,
      [key]: !prev[key],
    }));
  };

  /**
   * Get current language display information
   */
  const getCurrentLanguage = () => {
    return languageOptions.find(lang => lang.code === language) || languageOptions[0];
  };

  /**
   * Get translated menu items
   */
  const getTranslatedMenuItems = () => {
    return {
      forumItems: [
        {
          title: t('menu.wiki'),
          href: '/wiki',
          description: t('menu.wikiDesc'),
        },
        {
          title: t('menu.announcements'),
          href: '/announcements',
          description: t('menu.announcementsDesc'),
        },
      ],
      linksItems: [
        {
          title: t('menu.resources'),
          href: '/resources',
          description: t('menu.resourcesDesc'),
        },
      ]
    };
  };

  /**
   * Handle language change
   * @param {Language} newLanguage - New language code
   */
  const handleLanguageChange = (newLanguage: Language) => {
    changeLanguage(newLanguage);
    // Close mobile language dropdown if open
    if (mobileDropdowns.language) {
      setMobileDropdowns(prev => ({ ...prev, language: false }));
    }
  };

  // Get translated menu items
  const { forumItems: translatedForumItems, linksItems: translatedLinksItems } = getTranslatedMenuItems();

  return (
    <nav className={cn(
      // The search box (48rem) and full menu (80rem) need room at larger text sizes too.
      "@container sticky top-0 z-50 w-full",
      // Border and background: semi-transparent background with blur effect
      "border-b bg-background/95 backdrop-blur",
      // For browsers supporting backdrop-filter, use more transparent background
      "supports-[backdrop-filter]:bg-background/60"
    )}>
      {/* Main navigation container - max width constraint and centered */}
      <div className="flex h-14 @7xl:h-20 items-center justify-between gap-2 px-3 sm:px-6 @7xl:px-8 @min-[96rem]:px-16">

        {/* Logo area - click to return home */}
        <div className="flex min-w-0 items-center">
          {showBackButton && (
            <button
              onClick={onBackClick}
              className="mr-1 sm:mr-3 shrink-0 p-2.5 hover:bg-accent rounded-md transition-colors"
              aria-label="Go back"
            >
              <ArrowLeft className="w-5 h-5" />
            </button>
          )}
          <Link href="/" className="min-w-0" onClick={closeMobileMenu}>
            <Image
              className="dark:invert h-auto w-[150px] sm:w-[168px] @7xl:w-[180px] @min-[96rem]:w-[225px]"
              src="/project-consensus-icon.svg"
              alt="polyu.life-icon"
              width={225}
              height={60}
              priority
            />
          </Link>
          {/* Desktop navigation menu - moved next to logo and left-aligned */}
          <NavigationMenu className="hidden @7xl:flex ml-4 @min-[96rem]:ml-6">
            <NavigationMenuList className="gap-2">

              {/* Home navigation item - simple link without dropdown */}
              <NavigationMenuItem>
                <NavigationMenuLink
                  href="/"
                  className={customNavigationMenuTriggerStyle()}
                >
                  {t('navigation.forum')}
                </NavigationMenuLink>
              </NavigationMenuItem>

              {/* Latest course reviews - direct navigation item */}
              <NavigationMenuItem>
                <NavigationMenuLink
                  href="/courses/latest-reviews"
                  className={customNavigationMenuTriggerStyle()}
                >
                  {t('courses.latestReviews.title')}
                </NavigationMenuLink>
              </NavigationMenuItem>

              {/* Courses/Teachers navigation item - dropdown with browse options */}
              <NavigationMenuItem>
                <NavigationMenuTrigger className="h-12 px-3 @min-[96rem]:px-6 text-base font-medium">
                  {t('navigation.coursesTeachers')}
                </NavigationMenuTrigger>
                <NavigationMenuContent>
                  <ul className="grid w-[400px] gap-3 p-6">
                    <ListItem
                      title={t('navigation.browseCourses')}
                      href="/courses"
                    >
                      {t('navigation.browseCoursesDesc')}
                    </ListItem>
                    <ListItem
                      title={t('navigation.browseTeachers')}
                      href="/teachers"
                    >
                      {t('navigation.browseTeachersDesc')}
                    </ListItem>
                    <ListItem
                      title={t('navigation.advancedSearch')}
                      href="/courses/advanced-search"
                    >
                      {t('navigation.advancedSearchDesc')}
                    </ListItem>
                  </ul>
                </NavigationMenuContent>
              </NavigationMenuItem>

              {/* [More] navigation item - includes dropdown menu */}
              <NavigationMenuItem>
                {/* Trigger button - shows dropdown on click or hover */}
                <NavigationMenuTrigger className="h-12 px-3 @min-[96rem]:px-6 text-base font-medium">
                  {t('navigation.more')}
                </NavigationMenuTrigger>
                {/* Dropdown content container */}
                <NavigationMenuContent>
                  {/* Grid layout with responsive columns */}
                  <ul className="grid w-[500px] gap-3 p-6 md:w-[600px] md:grid-cols-2 lg:w-[700px]">
                    {translatedForumItems.map((item) => (
                      <ListItem
                        key={item.title}
                        title={item.title}
                        href={item.href}
                      >
                        {item.description}
                      </ListItem>
                    ))}

                    {translatedLinksItems.map((item) => (
                      <ListItem
                        key={item.title}
                        title={item.title}
                        href={item.href}
                      >
                        {item.description}
                      </ListItem>
                    ))}
                    <ListItem
                      key="about"
                      title={t('menu.about')}
                      href="/about"
                    >
                      {t('about.subtitle')}
                    </ListItem>
                  </ul>
                </NavigationMenuContent>
              </NavigationMenuItem>

            </NavigationMenuList>
          </NavigationMenu>
        </div>

        

        {/* Right side - Search bar, login, and mobile menu button */}
        <div className="flex shrink-0 items-center gap-1 sm:gap-2 @min-[96rem]:gap-4">
          {/* Search bar - visible on larger screens */}
          <SearchBar className="hidden @3xl:block @3xl:w-48 @5xl:w-64 @7xl:w-48 @min-[96rem]:w-64" onNavigate={closeMobileMenu} />

          {/* Notifications + Theme toggle */}
          <NotificationBell />
          <div className="hidden @3xl:block">
            <ThemeToggle />
          </div>

          {/* Language Switcher - visible on larger screens (hidden after login) */}
          {!isLoggedIn && (
            <div className="hidden @7xl:block">
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="outline" size="sm" className="flex items-center gap-2 h-9 px-3">
                    <span className="text-sm">{getCurrentLanguage().name}</span>
                    <ChevronDown size={12} className="opacity-50" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-40">
                  {languageOptions.map((langOption) => (
                    <DropdownMenuItem
                      key={langOption.code}
                      onClick={() => handleLanguageChange(langOption.code)}
                      className={cn(
                        "flex items-center gap-2 cursor-pointer",
                        language === langOption.code && "bg-accent text-accent-foreground"
                      )}
                    >
                      <span className="text-sm">{langOption.name}</span>
                      {language === langOption.code && (
                        <span className="ml-auto text-xs">✓</span>
                      )}
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          )}

          {/* User authentication component - visible on larger screens */}
          <div className="hidden @3xl:block">
            {!isLoading && accountMenu}
          </div>

          {/* Mobile menu button - only visible on small screens */}
          <button
            className="@7xl:hidden p-2 hover:bg-accent rounded-md transition-colors"
            onClick={() => setIsMobileMenuOpen(!isMobileMenuOpen)}
            aria-label="Toggle menu"
            aria-expanded={isMobileMenuOpen}
            aria-controls={isMobileMenuOpen ? "mobile-navigation" : undefined}
          >
            {/* Show different icon based on menu state */}
            {isMobileMenuOpen ? <X size={24} /> : <Menu size={24} />}
          </button>
        </div>
      </div>

      {/* Mobile navigation menu - only visible on mobile when menu is open */}
      {isMobileMenuOpen && (
        <div id="mobile-navigation" className="@7xl:hidden max-h-[calc(100dvh-3.5rem-1px)] overflow-y-auto overscroll-contain border-t bg-background pb-[env(safe-area-inset-bottom)]">
          <div className="mx-auto max-w-3xl px-4 py-2 space-y-1">

            <div className="@3xl:hidden py-2 flex flex-wrap items-center justify-between gap-2">
              <SearchBar className="w-full" onNavigate={closeMobileMenu} />
              <ThemeToggle />
              {!isLoading && accountMenu}
            </div>

            {/* Forum link - mobile simple link */}
            <Link
              href="/"
              className="block py-3 px-2 text-sm font-medium hover:bg-accent rounded-md transition-colors"
              onClick={closeMobileMenu}
            >
              {t('navigation.forum')}
            </Link>

            {/* Latest course reviews - mobile simple link */}
            <Link
              href="/courses/latest-reviews"
              className="block py-3 px-2 text-sm font-medium hover:bg-accent rounded-md transition-colors"
              onClick={closeMobileMenu}
            >
              {t('courses.latestReviews.title')}
            </Link>

              {/* Courses/Teachers collapsible section */}
            <div>
              {/* Courses/Teachers collapse button */}
              <button
                className="flex items-center justify-between w-full py-3 px-2 text-sm font-medium hover:bg-accent rounded-md transition-colors"
                aria-expanded={mobileDropdowns.courses}
                onClick={() => toggleMobileDropdown('courses')}
              >
                <span>{t('navigation.coursesTeachers')}</span>
                {/* Arrow icon - rotates 180 degrees when expanded */}
                <ChevronDown
                  size={16}
                  className={cn(
                    "transition-transform duration-200",
                    mobileDropdowns.courses && "rotate-180"
                  )}
                />
              </button>
              {/* Course Review submenu - only visible when expanded */}
              {mobileDropdowns.courses && (
                <div className="ml-4 mt-1 space-y-1">
                  <Link
                    href="/courses"
                    className="block py-2 px-3 text-sm hover:bg-accent rounded-md transition-colors"
                    onClick={closeMobileMenu}
                  >
                    <div className="font-medium">{t('navigation.browseCourses')}</div>
                    <div className="text-xs text-muted-foreground mt-1">
                      {t('navigation.browseCoursesDesc')}
                    </div>
                  </Link>
                  <Link
                    href="/teachers"
                    className="block py-2 px-3 text-sm hover:bg-accent rounded-md transition-colors"
                    onClick={closeMobileMenu}
                  >
                    <div className="font-medium">{t('navigation.browseTeachers')}</div>
                    <div className="text-xs text-muted-foreground mt-1">
                      {t('navigation.browseTeachersDesc')}
                    </div>
                  </Link>
                  <Link
                    href="/courses/advanced-search"
                    className="block py-2 px-3 text-sm hover:bg-accent rounded-md transition-colors"
                    onClick={closeMobileMenu}
                  >
                    <div className="font-medium">{t('navigation.advancedSearch')}</div>
                    <div className="text-xs text-muted-foreground mt-1">
                      {t('navigation.advancedSearchDesc')}
                    </div>
                  </Link>
                </div>
              )}
            </div>

            {/* More collapsible section */}
            <div>
              {/* More collapse button */}
              <button
                className="flex items-center justify-between w-full py-3 px-2 text-sm font-medium hover:bg-accent rounded-md transition-colors"
                aria-expanded={mobileDropdowns.more}
                onClick={() => toggleMobileDropdown('more')}
              >
                <span>{t('navigation.more')}</span>
                {/* Arrow icon - rotates 180 degrees when expanded */}
                <ChevronDown
                  size={16}
                  className={cn(
                    "transition-transform duration-200",
                    mobileDropdowns.more && "rotate-180"
                  )}
                />
              </button>
              {/* More submenu - only visible when expanded */}
              {mobileDropdowns.more && (
                <div className="ml-4 mt-1 space-y-1">
                  {translatedForumItems.map((item) => (
                    <Link
                      key={item.title}
                      href={item.href}
                      className="block py-2 px-3 text-sm hover:bg-accent rounded-md transition-colors"
                      onClick={closeMobileMenu}
                    >
                      <div className="font-medium">{item.title}</div>
                      <div className="text-xs text-muted-foreground mt-1">
                        {item.description}
                      </div>
                    </Link>
                  ))}
                  {translatedLinksItems.map((item) => (
                    <Link
                      key={item.title}
                      href={item.href}
                      className="block py-2 px-3 text-sm hover:bg-accent rounded-md transition-colors"
                      onClick={closeMobileMenu}
                    >
                      <div className="font-medium">{item.title}</div>
                      <div className="text-xs text-muted-foreground mt-1">
                        {item.description}
                      </div>
                    </Link>
                  ))}
                  {/* About link inside More submenu */}
                  <Link
                    href="/about"
                    className="block py-2 px-3 text-sm hover:bg-accent rounded-md transition-colors"
                    onClick={closeMobileMenu}
                  >
                    <div className="font-medium">{t('menu.about')}</div>
                    <div className="text-xs text-muted-foreground mt-1">
                      {t('about.subtitle')}
                    </div>
                  </Link>
                </div>
              )}
            </div>


            {/* Language Switcher - mobile collapsible */}
            <div className="border-t pt-2 mt-2">
              {/* Language collapse button */}
              <button
                className="flex items-center justify-between w-full py-3 px-2 text-sm font-medium hover:bg-accent rounded-md transition-colors"
                aria-expanded={mobileDropdowns.language}
                onClick={() => toggleMobileDropdown('language')}
              >
                <span>{t('navigation.language')}</span>
                {/* Arrow icon - rotates 180 degrees when expanded */}
                <ChevronDown
                  size={16}
                  className={cn(
                    "transition-transform duration-200",
                    mobileDropdowns.language && "rotate-180"
                  )}
                />
              </button>
              {/* Language options - only visible when expanded */}
              {mobileDropdowns.language && (
                <div className="ml-4 mt-1 space-y-1">
                  {languageOptions.map((langOption) => (
                    <button
                      key={langOption.code}
                      onClick={() => handleLanguageChange(langOption.code)}
                      className={cn(
                        "flex items-center gap-3 w-full px-3 py-2 text-sm rounded-md transition-colors text-left",
                        "hover:bg-accent hover:text-accent-foreground",
                        language === langOption.code
                          ? "bg-accent text-accent-foreground font-medium"
                          : ""
                      )}
                    >
                      <span>{langOption.name}</span>
                      {language === langOption.code && (
                        <span className="ml-auto text-xs">✓</span>
                      )}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </nav>
  );
}
