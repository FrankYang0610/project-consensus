"use client";

import * as React from "react";
import Link from "next/link";
import { webUrl } from "@/lib/links";
import { useParams } from "next/navigation";
import { SiteNavigation } from "@/components/SiteNavigation";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useI18n } from "@/hooks/use-i18n";
import { fetchTeacherById, fetchTeacherCourses } from "@/lib/api/teacher";
import { formatTerm, sortTerms } from "@/lib/course-utils";
import { Avatar } from "@/components/Avatar";
import { useResource } from "@/hooks/use-resource";
import { Button } from "@/components/ui/button";

function ProfileLink({ href, children }: { href: string; children: React.ReactNode }) {
  const url = webUrl(href);
  if (!url) return <span className="break-all">{children}</span>;
  return (
    <a className="text-primary underline break-all" href={url.href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}


export default function TeacherDetailPage() {
  const { t } = useI18n();
  const params = useParams();
  const teacherId = params.teacherId as string;

  const profile = useResource(teacherId, init => fetchTeacherById(teacherId, init));
  const courseList = useResource(teacherId, init => fetchTeacherCourses(teacherId, init));
  const teacher = profile.data;
  const courses = courseList.data ?? [];

  if (profile.loading) {
    return (
      <>
        <SiteNavigation />
        <div className="min-h-screen bg-background">
          <main className="w-full py-8">
            <div className="container mx-auto px-4 max-w-3xl">
              <Card>
                <CardContent className="pt-6">
                  <p className="text-muted-foreground text-center">{t('teachers.loading')}</p>
                </CardContent>
              </Card>
            </div>
          </main>
        </div>
      </>
    );
  }

  // Not found state
  if (!teacher) {
    return (
      <>
        <SiteNavigation />
        <div className="min-h-screen bg-background">
          <main className="w-full py-8">
            <div className="container mx-auto px-4 max-w-3xl">
              <Card>
                <CardContent className="pt-6">
                  {profile.error ? (
                    <Button variant="outline" onClick={profile.retry}>{t('common.loadFailedRetry')}</Button>
                  ) : <p className="text-muted-foreground text-center">{t('teachers.notFound')}</p>}
                </CardContent>
              </Card>
            </div>
          </main>
        </div>
      </>
    );
  }

  return (
    <>
      <SiteNavigation />
      <div className="min-h-screen bg-background">
        <main className="w-full py-6 sm:py-8">
          <div className="container mx-auto px-4 max-w-5xl grid grid-cols-1 gap-6 wrap-anywhere">
            {/* Header card */}
            <Card>
              <CardContent className="sm:pt-6">
                <div className="flex flex-col sm:flex-row items-start sm:items-center gap-4 sm:gap-6">
                  <Avatar name={teacher.name} src={teacher.avatarUrl} size={80} initialsLength={2} className="size-20 border text-2xl" />
                  <div className="min-w-0">
                    <h1 className="text-xl sm:text-2xl font-semibold leading-tight">{teacher.name}</h1>
                    <div className="text-sm text-muted-foreground mt-1">
                      {[teacher.title, teacher.department].filter(Boolean).join(' · ')}
                    </div>
                    {teacher.rosterOnly && (
                      <p className="mt-2 max-w-prose text-sm text-muted-foreground">{t("teacher.rosterNote")}</p>
                    )}
                  </div>
                  <div className="sm:ml-auto shrink-0 grid grid-cols-3 gap-2 sm:gap-4 w-full sm:w-auto">
                    <div className="text-center">
                      <div className="text-2xl font-semibold">{teacher.rating?.overall?.toFixed(1) ?? '—'}</div>
                      <div className="text-xs text-muted-foreground">{t('teacher.stats.overall')}</div>
                    </div>
                    <div className="text-center">
                      <div className="text-2xl font-semibold">{courseList.data?.length ?? '—'}</div>
                      <div className="text-xs text-muted-foreground">{t('teacher.stats.courses')}</div>
                    </div>
                    <div className="text-center">
                      <div className="text-2xl font-semibold">{teacher.rating?.reviewsCount ?? 0}</div>
                      <div className="text-xs text-muted-foreground">{t('teacher.stats.reviews')}</div>
                    </div>
                  </div>
                </div>
              </CardContent>
            </Card>

            {/* Contact & About */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
              <Card className="md:col-span-2">
                <CardHeader>
                  <CardTitle className="text-lg">{t('teacher.about')}</CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="space-y-4 text-sm text-foreground">
                    {teacher.biography && (
                      <div>
                        <div className="text-muted-foreground mb-1">{t('teacher.biography')}</div>
                        <div className="whitespace-pre-line leading-7">{teacher.biography}</div>
                      </div>
                    )}
                    {teacher.researchInterests && (
                      <div>
                        <div className="text-muted-foreground mb-1">{t('teacher.researchInterests')}</div>
                        <div className="whitespace-pre-line leading-7">{teacher.researchInterests}</div>
                      </div>
                    )}
                    {teacher.academicAndProfessionalExperience && (
                      <div>
                        <div className="text-muted-foreground mb-1">{t('teacher.experience')}</div>
                        <div className="whitespace-pre-line leading-7">{teacher.academicAndProfessionalExperience}</div>
                      </div>
                    )}
                    {teacher.professionalQualifications && (
                      <div>
                        <div className="text-muted-foreground mb-1">{t('teacher.qualifications')}</div>
                        <div className="whitespace-pre-line leading-7">{teacher.professionalQualifications}</div>
                      </div>
                    )}
                    {!teacher.biography && !teacher.researchInterests && !teacher.academicAndProfessionalExperience && !teacher.professionalQualifications && (
                      <div className="text-muted-foreground">{t('teachers.noBio')}</div>
                    )}
                  </div>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="text-lg">{t('teacher.contact')}</CardTitle>
                </CardHeader>
                <CardContent className="space-y-2 text-sm">
                  {teacher.email && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.email')}</div>
                      <div className="truncate">{teacher.email}</div>
                    </div>
                  )}
                  {teacher.office && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.office')}</div>
                      <div>{teacher.office}</div>
                    </div>
                  )}
                  {teacher.officeHours && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.officeHours')}</div>
                      <div>{teacher.officeHours}</div>
                    </div>
                  )}
                  {teacher.websiteUrl && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.homepage')}</div>
                      <ProfileLink href={teacher.websiteUrl}>
                        {teacher.websiteName || teacher.websiteUrl}
                      </ProfileLink>
                    </div>
                  )}
                  {teacher.phone && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.phone')}</div>
                      <div className="truncate">{teacher.phone}</div>
                    </div>
                  )}
                  {teacher.profileUrl && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.profile')}</div>
                      <ProfileLink href={teacher.profileUrl}>
                        {teacher.profileUrl}
                      </ProfileLink>
                    </div>
                  )}
                  {teacher.scholarsHubUrl && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.scholarsHub')}</div>
                      <ProfileLink href={teacher.scholarsHubUrl}>
                        {teacher.scholarsHubUrl}
                      </ProfileLink>
                    </div>
                  )}
                  {teacher.orcid && (teacher.orcid.id || teacher.orcid.url) && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.orcid')}</div>
                      {teacher.orcid.url ? (
                        <ProfileLink href={teacher.orcid.url}>
                          {teacher.orcid.id || teacher.orcid.url}
                        </ProfileLink>
                      ) : (
                        <div className="truncate">{teacher.orcid.id}</div>
                      )}
                    </div>
                  )}
                  {teacher.scopus && (teacher.scopus.id || teacher.scopus.url) && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.scopus')}</div>
                      {teacher.scopus.url ? (
                        <ProfileLink href={teacher.scopus.url}>
                          {teacher.scopus.id || teacher.scopus.url}
                        </ProfileLink>
                      ) : (
                        <div className="truncate">{teacher.scopus.id}</div>
                      )}
                    </div>
                  )}
                  {teacher.researchId && (teacher.researchId.id || teacher.researchId.url) && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.researcherId')}</div>
                      {teacher.researchId.url ? (
                        <ProfileLink href={teacher.researchId.url}>
                          {teacher.researchId.id || teacher.researchId.url}
                        </ProfileLink>
                      ) : (
                        <div className="truncate">{teacher.researchId.id}</div>
                      )}
                    </div>
                  )}
                  {typeof teacher.yearsExperience === 'number' && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.yearsExperience')}</div>
                      <div>{teacher.yearsExperience}</div>
                    </div>
                  )}
                  {teacher.languages && teacher.languages.length > 0 && (
                    <div>
                      <div className="text-muted-foreground">{t('teacher.languages')}</div>
                      <div>{teacher.languages.join(' / ')}</div>
                    </div>
                  )}
                </CardContent>
              </Card>
            </div>

            {/* Courses taught */}
            <Card>
              <CardHeader>
                <CardTitle className="text-lg">{t('teacher.coursesTaught')}</CardTitle>
              </CardHeader>
              <CardContent>
                {courseList.loading ? <p>{t('teachers.loading')}</p> : courseList.error ? (
                <Button variant="outline" onClick={courseList.retry}>{t('common.loadFailedRetry')}</Button>
              ) : courses.length === 0 ? (
                  <div className="text-sm text-muted-foreground">{t('teacher.noCourses')}</div>
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {courses.map((course) => {
                      const sourceTerms =
                        (course.terms && course.terms.length > 0)
                          ? course.terms
                          : (course.term ? [course.term] : []);
                      const orderedTerms = sourceTerms.length > 0 ? sortTerms(sourceTerms) : [];

                      return (
                        <Link prefetch={false} key={course.courseId} href={`/courses/${course.courseId}`} className="block h-full">
                          <div className="border rounded p-3 hover:border-primary transition-colors h-full flex flex-col">
                            <div className="flex items-center gap-2 flex-wrap text-xs text-muted-foreground">
                              <span className="text-sm">
                                {course.subjectCode}
                              </span>
                              {orderedTerms.map((tm, idx) => (
                                <span
                                  key={`${tm.year}-${tm.semester}-${idx}`}
                                  className="inline-flex items-center px-2 py-0.5 rounded-md bg-muted text-muted-foreground text-xs"
                                >
                                  {formatTerm(tm, t)}
                                </span>
                              ))}
                            </div>
                            <div className="font-medium truncate mt-1">{course.title}</div>
                            {course.coTeachers && course.coTeachers.length > 0 && (
                              <div className="mt-2">
                                <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-muted text-muted-foreground text-xs">
                                  {t('teacher.coTaughtWith', { names: course.coTeachers.map(ct => ct.name).join(', ') })}
                                </span>
                              </div>
                            )}
                            <div className="flex-1" />
                          </div>
                        </Link>
                      );
                    })}
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </main>
      </div>
    </>
  );
}
