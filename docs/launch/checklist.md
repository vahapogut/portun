# What to do by hand, in order

Nothing in this folder was posted, pushed or released. These steps are yours.

## Before the day

1. Read every draft aloud once and put it in your own words. Keep the statement that
   every post carries: the review was your own, not an independent audit, and no
   independent security audit has been done.
2. If your review of the research agent and the friction log is still running, wait for its
   result. If it finds something, fix it first.
3. PyPI was checked on 17 December 2026: its install index shows every version before
   0.2.0 (0.1.0 to 0.1.4) as yanked, each with its advisory as the reason. Look once more
   on the day that the latest version (0.2.1 now) is not yanked. The drafts name
   both findings and their advisories, and say that the versions before 0.2.0 are yanked.
4. Check that both advisory pages open when you are signed out:
   https://github.com/vahapogut/portun/security/advisories/GHSA-9476-pw48-2w23 and
   https://github.com/vahapogut/portun/security/advisories/GHSA-mhcc-p2rc-95cg
5. The README with the first screen and the Security section is on GitHub, and the page
   on PyPI shows the text of 0.2.1. If you change the README again before you post, the
   PyPI page keeps the text of 0.2.1 until the next release.
6. Open the repository signed out, in a private window: the README renders, the first
   screen shows the error, the links work, the CI badge or run is green.
7. In a clean virtual environment, run the five commands of the first screen and the
   "break it" step. This is what every visitor will do first. Check that it installed
   0.2.1 or later (`portun version`): the drafts and the README use the syntax of 0.2 (`use
   demo.mail`, `@source` with both words), which 0.1 does not parse.

## The day

8. Read the Show HN guidelines again: https://news.ycombinator.com/showhn.html. Do not ask
   anyone to upvote.
9. Post the Show HN with the title and the URL from [show-hn.md](show-hn.md), then add the
    first comment yourself.
10. Stay for the first hours and answer. [faq.md](faq.md) has draft answers. Where a
    criticism is right, say so and open an issue for it.
11. Post to r/Python from [short-posts.md](short-posts.md) only after reading that
    subreddit's current rules for showcase posts; change the headings to the ones it asks
    for.
12. Post the thread on X and the LinkedIn text from [short-posts.md](short-posts.md).
13. Publish [post.md](post.md) where you write (it needs a home that is yours), and link
    it from the README afterwards if you want.

## After

14. Watch the private vulnerability reports and the issues for a week. A security report
    comes before everything else.
15. Write down what people asked that the FAQ did not answer, and what they got wrong
    because the README was unclear. That goes into the plan for the next release.
