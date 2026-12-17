# What to do by hand, in order

Nothing in this folder was posted, pushed or released. These steps are yours.

## Before the day

1. Read every draft aloud once and put it in your own words. Keep the statement that
   every post carries: the review was your own, not an independent audit, and no
   independent security audit has been done.
2. Wait for the result of the outside trial of the research agent and the friction log. If
   it finds something, fix it first.
3. PyPI was checked on 17 December 2026: its install index shows 0.1.0, 0.1.1 and 0.1.2 as
   yanked. Look once more on the day that 0.1.3 is still the latest version.
4. Check that the advisory page opens when you are signed out:
   https://github.com/vahapogut/portun/security/advisories/GHSA-9476-pw48-2w23
5. Push the commits of this part, so that the README on GitHub has the new first screen and
   the Security section. The page on PyPI keeps the README of 0.1.3 until the next release:
   either accept that, or release a version with the new README before you post.
6. Open the repository signed out, in a private window: the README renders, the first
   screen shows the error, the links work, the CI badge or run is green.
7. In a clean virtual environment, run the five commands of the first screen and the
   "break it" step. This is what every visitor will do first.
8. If the person who found the leak through the notes file in the outside trial wants to
   be named, add the name to the drafts and the friction log.

## The day

9. Read the Show HN guidelines again: https://news.ycombinator.com/showhn.html. Do not ask
   anyone to upvote.
10. Post the Show HN with the title and the URL from [show-hn.md](show-hn.md), then add the
    first comment yourself.
11. Stay for the first hours and answer. [faq.md](faq.md) has draft answers. Where a
    criticism is right, say so and open an issue for it.
12. Post to r/Python from [short-posts.md](short-posts.md) only after reading that
    subreddit's current rules for showcase posts; change the headings to the ones it asks
    for.
13. Post the thread on X and the LinkedIn text from [short-posts.md](short-posts.md).
14. Publish [post.md](post.md) where you write (it needs a home that is yours), and link
    it from the README afterwards if you want.

## After

15. Watch the private vulnerability reports and the issues for a week. A security report
    comes before everything else.
16. Write down what people asked that the FAQ did not answer, and what they got wrong
    because the README was unclear. That goes into the plan for 0.2.
