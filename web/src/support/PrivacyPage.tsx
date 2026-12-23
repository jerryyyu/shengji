import type { ReactNode } from "react";
import InfoHead from "./InfoHead";
import { followInfoLink } from "./route";

export const PRIVACY_UPDATED = "2026-12-23";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="privacy-section">
      <h2>{title}</h2>
      {children}
    </section>
  );
}

const SupportLink = ({ children = "support form" }: { children?: ReactNode }) => (
  <a href="/support" onClick={(e) => followInfoLink(e, "support")}>{children}</a>
);

const TermsLink = () => (
  <a href="/terms" onClick={(e) => followInfoLink(e, "terms")}>Terms of use</a>
);

export default function PrivacyPage() {
  return (
    <div className="screen lobby-screen info-screen">
      <article className="panel games-panel info-panel privacy">
        <InfoHead title="Privacy" />
        <p className="info-small">Last updated {PRIVACY_UPDATED}</p>
        <p className="info-text">
          Sheng Ji is a card game you play in a browser at playshengji.com or in the iOS app, which
          shows the same site. This page says what the game keeps and why. We don’t show ads, we don’t
          sell or share your data, and we use no third-party analytics or tracking services. The game
          keeps anonymous usage events of its own, described below. The <TermsLink /> are the rules
          for playing.
        </p>

        <Section title="Playing as a guest">
          <p>
            On the website you can play without an account. You type a name, which the other players
            at your table see. Your browser remembers that name, the last room you were in (so you can rejoin it), a
            seat token for that room, and your settings, such as sound, haptics and the coach. These
            stay on your device in its local storage; clearing the site’s data removes them.
          </p>
          <p>
            Your browser, or the app, also keeps a random device key, which it sends when it connects
            so the server can tell two tabs on one device from two people. The server keeps it in
            memory for queues and seats and to recognise a returning guest, and never stores it with
            your games or account. It travels in the
            connection’s address, so our server’s console logs (below) may record it when you
            connect; those lines hold no account id.
          </p>
        </Section>

        <Section title="Accounts in the iOS app">
          <p>
            From version 1.0.1, the iOS app makes you an account the first time it sets you up to
            play online, with no sign-in. Games played offline make none. It keeps the name you chose as a guest when no one else uses it and it passes our name checks;
            otherwise our server gives it a random name, such as “Lucky Tractor”. You can change it in Me. Other players see that name at the table, on the leaderboard and in the game
            records.
          </p>
          <p>
            The app keeps a random secret key in this device’s keychain. It is not synced to iCloud.
            Our server stores only a one-way hash of the key, never the key itself.
          </p>
          <p>
            For the account we store its name, when it was made and last used, and the same rating,
            rating history, saved games and blocks as any account (below). We store no email, no real
            name and no advertising or hardware identifier.
          </p>
          <p>
            Linking Google or Apple is optional. If you link one, we also store what that sign-in
            shares (below).
          </p>
          <p>
            An account that has played no ranked round is deleted after 30 days unused, and any app
            account after 12 months unused, the same way as Delete account (below). Neither happens
            while its 30-day sign-in is still open. An account linked to Google or Apple, or holding a
            purchase that was not refunded, is not deleted this way.
          </p>
          <p>
            After its first ranked round the account can appear on the leaderboard, which lists the
            top-rated players who leave “Show me on the leaderboard” on in Me. To delete the account, open Me and choose Delete account.
            Deleting the app does not delete the account.
          </p>
        </Section>

        <Section title="Game records">
          <p>
            Every game played on the server is recorded: the room code, the name at each seat, the
            cards dealt and played, trump declarations, the results, the time, and the table chat. These records
            hold no email, account id or IP address. We use them to run the game and its replays, to
            show your game history and ratings, and to improve the computer players, which learn from
            them. They have no fixed expiry.
          </p>
        </Section>

        <Section title="Table chat">
          <p>
            Table chat passes through an automatic filter that hides offensive words before anyone
            sees it. Chat during a game is written to the game record, as filtered, with the seat it
            came from. Chat at a table before its game starts is held in memory and carried into the
            game’s on-screen scrollback, rather than written to its game record; recent lines may
            also be saved with a player report.
          </p>
        </Section>

        <Section title="Signing in with Google or Apple">
          <p>
            On the website, signing in is optional; it lets you keep your games and get a rating. You
            can sign in with Google, or with Apple in the iOS app. For either, we store the display name you choose (if
            any) and when you signed up and last signed in, and, if we suspend the account under the
            Terms, when we did.
          </p>
          <p>
            With Google we store your Google account id, email address, name and profile picture link
            as Google provides them.
          </p>
          <p>
            With Apple we store your Apple account id and the name and email address Apple shares with
            us, if any. Apple shares your name only the first time you sign in, and the email address
            may be a private relay address if you chose to hide yours. We also keep a token from Apple
            on our server and send it only to Apple, to revoke the app’s access when you delete your
            account; it is not returned to your device.
          </p>
          <p>
            Signing in sets a cookie holding a random session token that lasts 30 days. We store only
            a one-way hash of that token, never the token itself. Signing out ends the session.
          </p>
          <p>
            While you are signed out and sign-in is offered, the page loads Google’s sign-in script
            from accounts.google.com; while you are signed in, your profile picture is loaded from
            Google’s servers. In the iOS app, sign-in uses Google’s and Apple’s own sign-in screens.
            Google’s and Apple’s own privacy policies cover what they do with those requests.
          </p>
        </Section>

        <Section title="Saved games">
          <p>
            For a player with an account we link it to the seat and rounds you played, with each
            game’s final levels and wins, so you can see your games and replay them. Saved games are
            kept for twelve months. You can remove any game from your history in Me, under Games.
          </p>
        </Section>

        <Section title="Ratings and the leaderboard">
          <p>
            Players with an account get a rating; guests are unranked. For your account we store your
            current rating, how many ranked rounds it rests on, and one entry per ranked round: the
            game and round, your team and whether it won, the levels it moved, your rating before
            and after and the change, whether the round was abandoned, your partner’s name at the
            table (or that the partner was a computer player) and how many opponents were computer
            players.
          </p>
          <p>
            The leaderboard shows your display name with your rating, ranked rounds, levels per round
            and this week’s change, and anyone who opens it can see it. It never shows your email or
            account id. You can leave the leaderboard with “Show me on the leaderboard” in Me;
            your rating keeps updating either way.
          </p>
        </Section>

        <Section title="Purchases">
          <p>
            In the iOS app you can buy companion looks and tables through Apple. You do not need to sign in: a
            purchase can be held by the account the app makes on your device. When you buy or restore one, the app sends our server Apple’s signed
            record of the purchase, and the server checks Apple’s signature before using it. For each
            purchase we store the account that holds it, the product, Apple’s transaction ids, the
            purchase date, the App Store country, whether it was a test purchase, and when we checked
            it. We keep it with your account so what you bought stays yours on every device you sign in on.
          </p>
          <p>
            An account that is offered the store, signed in or not, gets a random
            purchase code, which the app gives Apple with a purchase so that Apple’s record names the
            account that paid. Apple tells our server about refunds: a
            refunded purchase is kept, marked with the refund date, and what it bought is removed from the
            account. A purchase never gives us your card or other payment details.
          </p>
          <p>
            If you delete your account, its purchase records stay with no account attached, so a
            purchase can be restored onto a new account from the same Apple ID. Its purchase code is
            kept, marked deleted, along with the deleted account’s internal number.
          </p>
        </Section>

        <Section title="Usage events">
          <p>
            To find where the app is confusing or slow, it sends our server short usage events: which
            screen you opened and how long you stayed on the one before, which of a fixed set of
            buttons you tapped, how long a turn took and how often you changed your selection, which
            notices you saw, which screen you were on when you took a screenshot in the app (never the
            picture), the steps of a sign-in (which button, and whether it went through), when
            you joined or left the queue (ranked or casual) and how long you waited, when the app opened,
            which How to play steps you saw, and when a round started and how it ended (the kind of
            table, how many bots, how many tricks, whether your side won, or whether you left). Rounds
            played on your device, offline or nearby, are only counted, and the counts are sent the next
            time you are online. When a sign-in fails, its event gives a general reason, such as no
            connection, and never anything about who you are. In the Collection we count
            whether you saw a price, a sign-in button, “Coming soon” or a link to the app, and whether a
            purchase was started, cancelled or failed. We record only whether it was a companion or a table,
            never which one or what it cost. We also count which screen you were on when you left, and
            whether this device came back within a week or later. We mark events from our own team’s
            accounts so we can leave them out. The Collection counts are kept only as daily totals,
            with none of the details that follow. Our other events also say whether you were a guest,
            signed in only on this device, or signed in with Apple or Google (not who),
            whether you were in the iPhone app, a browser or the site added to your home screen, whether
            the screen is a phone, a phone on its side or wide, whether this is the first visit on this
            device, roughly how long ago this device first opened the game (the same day, the next day,
            within a week, a month, or longer) and how many visits it has made (one, two, a few, or
            more), the app's language, the app version, whether a script is driving the page (as the
            browser reports it, so our own tests are left out of the counts), and a random id that
            lasts for one connection.
            To tell those, your device keeps the day it first opened the game, a count of its
            visits, whether it has played a round or come back, and, while a round is open, that round's kind and
            trick count; only the rough ranges are sent. Each browser, and in the iPhone app each of
            its online and offline pages, keeps these on its own. Each sign-in is also
            counted, by Apple or Google and whether it made a new account, with no id at all.
          </p>
          <p>
            When you share an invite link, it carries a random code for your device so we can count
            how many friends join from your invites. Your device keeps the code and puts the same one
            on every link it shares. We store only a scrambled version of it, never your name or
            account, with the events of your invites: a link shared, a link opened, and a friend
            seated. Because it stays the same, it groups those events across visits, and with the
            other events of the connection each one came from. Clearing the site’s data gives your
            device a new code.
          </p>
          <p>
            The events hold no name, account id, email, IP address, device key, room code, cards,
            chat or anything you type, and nothing links them to who you are. We use them only to improve the
            app. They are kept on our server, apart from the game records, and our server removes
            the days older than 90 days as new events arrive.
            Practice games played offline send nothing.
          </p>
        </Section>

        <Section title="Reporting a player">
          <p>
            A signed-in player can report another player at the table, signed in or a guest. A report
            stores the room and round, the reason chosen (abuse, spam, cheating or other), the names of
            the two players, the account of each one who is signed in, and the table’s last 20 chat lines, with
            who wrote each and when. Only we read reports, to enforce the <TermsLink />; the reported
            player is not told about the report. Reports are kept until we delete them.
          </p>
        </Section>

        <Section title="Blocking a player">
          <p>
            You can block another player at the table, signed in or a guest. From then on our server
            does not send you their chat, in that game or any later one, and the player is not told.
            If you and the player you block are both signed in, we store the pair of accounts and the
            time, until you unblock them or either account is deleted. Any other block is held in our
            server’s memory, linked to this device, until the server restarts.
          </p>
        </Section>

        <Section title="Support messages">
          <p>
            When you use the <SupportLink />, we store the topic, your message, the email address if
            you give one, your account id and display name if you are signed in, your browser’s user
            agent and the app version, and the time. Messages are kept on our server for us to read
            and are not sent to anyone else.
          </p>
        </Section>

        <Section title="IP addresses and server logs">
          <p>
            Your IP address is used in memory to limit how often sign-in, account changes, saved-game
            reads and support messages can be attempted. It is not written to the game records or the
            accounts database. Our server’s console logs, kept by our host, record requests and errors
            for troubleshooting.
          </p>
        </Section>

        <Section title="Where it is kept">
          <p>
            The game runs on Fly.io, on a server in the United States, and everything above is stored
            there.
          </p>
        </Section>

        <Section title="Deleting your account">
          <p>
            You can delete your account in the app: open Me and choose Delete account. That removes
            your account record, your sessions, an app account’s key hash, your saved-game links,
            your rating, your rating history and the blocks you made, or others made of you, at once.
            A game that another account also saved stays in that account’s history. If you signed in
            with Apple, we also ask Apple to revoke the app’s access to your Apple ID.
          </p>
          <p>
            The game records stay, because they never held your account; they still carry the name
            you played under, and so does the rating history of any signed-in partner you played
            with. Usage events were never linked to you. Support messages and player reports are kept
            apart from your account and are not removed with it. If you can’t use the app, or want
            those removed too, write to us through the <SupportLink /> with the topic Account. You
            can remove single games from your history yourself in Me, under Games.
          </p>
        </Section>

        <Section title="Children">
          <p>
            Sheng Ji is not directed at children under 13, and we do not knowingly collect personal
            information from them. If you think a child under 13 has signed in, tell us through the{" "}
            <SupportLink /> and we will delete the account.
          </p>
        </Section>

        <Section title="Automated play">
          <p>
            Every seat is for a person or for one of the game’s own computer players. AI agents,
            LLM-driven tools, browser automation and other automated clients must not create or join
            rooms, queue for matches, play games, or act on behalf of a player, whether through this
            page, the app or the server’s connections. Reading and linking to the public pages, such
            as the rules, is fine.
          </p>
        </Section>

        <Section title="Contact">
          <p>
            Questions or requests about your data: use the <SupportLink />.
          </p>
        </Section>

        <p className="info-small">
          If this policy changes, this page will show the new date.
        </p>
      </article>
    </div>
  );
}
