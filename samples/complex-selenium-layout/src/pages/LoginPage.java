package demo.pages;

import demo.ui_base.BasePage;
import org.openqa.selenium.WebDriver;
import org.openqa.selenium.WebElement;
import org.openqa.selenium.support.FindBy;

public class LoginPage extends BasePage {
    @FindBy(id = "user-name") private WebElement usernameInput;
    @FindBy(id = "password") private WebElement passwordInput;
    @FindBy(id = "login-button") private WebElement loginButton;
    @FindBy(css = "[data-test='error']") private WebElement errorMessage;

    public LoginPage(WebDriver driver) { super(driver); }
    public void open(String url) { driver.get(url); }
    public void enterUsername(String username) { usernameInput.sendKeys(username); }
    public void enterPassword(String password) { passwordInput.sendKeys(password); }
    public void clickLogin() { loginButton.click(); }
    public void login(String username, String password) { enterUsername(username); enterPassword(password); clickLogin(); }
    public String getErrorMessage() { return errorMessage.getText(); }
}
